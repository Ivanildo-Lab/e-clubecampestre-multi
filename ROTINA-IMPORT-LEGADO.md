# Rotina de importação do sistema legado (Access) para a VPS — sem dump

> Objetivo: colocar **Sócios**, **Dependentes**, **Convênios** e **Categorias** do sistema
> legado direto no MySQL de produção, **sem gerar/aplicar dump**, sem arriscar o restante do
> banco.

O comando é `socios/management/commands/import_socios_legado.py` (versionado no repositório,
portanto dentro da imagem do container após o deploy).

---

## 1. Premissas — escolha o cenário primeiro

| | **Cenário A — complementar** | **Cenário B — substituir dados legados** |
|---|---|---|
| Situação | VPS vazia, ou só falta uma parte | Já houve importação antiga e **defasada** (cliente continuou no Access e agora vai migrar) |
| Flag | `--skip-existing` | `--truncate` |
| O que apaga | nada | `lancamentocaixa`, `mensalidade`, `conta`, `core_dependente`, `core_socio` |
| Idempotente | sim | não (recria tudo) |

> **`--truncate` é GLOBAL — apaga de TODAS as empresas**, não só a `--empresa` escolhida.
> `truncate()` faz `model.objects.all().delete()`. Antes de usar, confirme que as outras
> empresas não têm dado que precise sobreviver (ver §5).

Convênio e Categoria **não dependem de ID**: o comando resolve `CodConvenio` → descrição
(em `qryConvenios.txt`) → procura pelo **nome** no banco de destino e reusa o que já existir.
IDs diferentes entre bancos nunca afetam o vínculo.

Os 3 exports `.txt` do Access **não são versionados** (contêm CPF). São copiados para a VPS
**na mão** e nunca entram no git nem na imagem Docker.

---

## 2. Descobrir os nomes dos containers

```bash
docker ps --format 'table {{.Names}}\t{{.Image}}'
```

- `APP` — container do Django (o que roda `gunicorn`)
- `MYSQL` — container do MySQL

```bash
export APP="<nome_do_app>"
export MYSQL="<nome_do_mysql>"
```

> O nome do container **muda a cada deploy** (Coolify acrescenta um sufixo com timestamp).
> Sempre redefina `APP` ao abrir uma nova sessão — se estiver vazio, o `docker exec` falha
> com `invalid container name or ID: value is empty`.

---

## 3. Descobrir o `id` da empresa (sem senha de MySQL)

```bash
docker exec -i "$APP" python manage.py shell <<'EOF'
from core.models import Empresa, Socio, Convenio, CategoriaSocio
for e in Empresa.objects.all().order_by('id'):
    print("id=%-3s %-30s socios=%-5d convenios=%-3d categorias=%d" % (
        e.id, str(e.nome)[:30], Socio.objects.filter(empresa=e).count(),
        Convenio.objects.filter(empresa=e).count(),
        CategoriaSocio.objects.filter(empresa=e).count()))
EOF
```

Se o `--empresa` não for o valor certo, **os dados vão para a empresa errada**.

---

## 4. Subir os 3 arquivos para o container

**No seu PC**, de `e-clubecampestre-multi`:

```powershell
scp qrySociosTxt.txt qryDependentes.txt qryConvenios.txt root@<IP_DO_VPS>:/tmp/
```

`<IP_DO_VPS>` = `hostname -I` na VPS (a primeira saída). O hostname interno (ex. `srv2077367`)
**não resolve de fora** — nem `srv2077367.hstgr.cloud`.

**Na VPS:**

```bash
# 1. criar o diretório ANTES (o docker cp sozinho não garante isso)
docker exec -i "$APP" sh -c 'rm -rf /tmp/legado && mkdir -p /tmp/legado'

# 2. copiar via stdin — binário, sem re-encoding, cria o caminho sozinho
docker exec -i "$APP" sh -c 'cat > /tmp/legado/qrySociosTxt.txt'    < /tmp/qrySociosTxt.txt
docker exec -i "$APP" sh -c 'cat > /tmp/legado/qryDependentes.txt'  < /tmp/qryDependentes.txt
docker exec -i "$APP" sh -c 'cat > /tmp/legado/qryConvenios.txt'    < /tmp/qryConvenios.txt

# 3. conferir TAMANHO EM BYTES (a prova real de integridade)
docker exec -i "$APP" sh -c 'ls -la /tmp/legado && wc -l /tmp/legado/*.txt'
```

> **`docker cp` não é confiável aqui** — testado na prática, imprimiu
> `Successfully copied ...` e o arquivo não apareceu no container. O redirect via stdin
> funcionou e é binário (não converte encoding, como acontece ao colar/editar em painel web).

**Valores de referência** (export `qrySociosTxt.txt` / `qryDependentes.txt` / `qryConvenios.txt`):

| Arquivo | Bytes | Linhas **físicas** | Linhas **lógicas** (CSV) |
|---|---:|---:|---:|
| qrySociosTxt.txt | 178062 | 935 | 657 |
| qryDependentes.txt | 192880 | 2092 | 2084 |
| qryConvenios.txt | 971 | 44 | 43 |

> As linhas físicas são **maior** que as lógicas porque os campos entre aspas contêm quebras
> de linha (endereços). Por isso a conferência correta é o **tamanho em bytes**, não `wc -l`
> contra a contagem de registros.

**Os 3 arquivos são obrigatórios.** Sem `qryConvenios.txt` o comando aborta; se a descrição
de um código faltar, aquele sócio recebe convênio `NULL` (reportado como `AVISO`).

---

## 5. Diagnóstico antes de qualquer coisa destrutiva

```bash
docker exec -i "$APP" python manage.py shell <<'EOF'
from django.apps import apps
for m in sorted(apps.get_models(), key=lambda x: x._meta.label):
    try:
        print("%-45s %d" % (m._meta.label, m.objects.count()))
    except Exception as e:
        print("%-45s ERRO %s" % (m._meta.label, e))
EOF
```

Anote **tudo**. Numa eventual substituição, você vai precisar provar que
`estoque.Produto`, `vendas.Venda`, `usuarios.Usuario`, `financeiro.Caixa`,
`formas_pagamento`, `sessions` etc. **não mudaram de número**.

Cuidado com o que `--truncate` **não** toca e com o que **não pode** ser apagado à toa:

- `vendas.Venda.socio` é `SET_NULL` → o registro fica, só perde o vínculo.
- `financeiro.Mensalidade.socio` é **`PROTECT`** → é **isso** que impede um
  `DELETE FROM core_socio` simples. O `--truncate` resolve na ordem certa.
- `core.CategoriaSocio` e `core.Convenio` **não são** apagados pelo `--truncate`.

### Backup (30 s, sem precisar de senha do MySQL)

```bash
docker exec -i "$APP" python manage.py dumpdata \
  core.socio core.dependente core.convenio \
  financeiro.mensalidade financeiro.conta financeiro.lancamentocaixa \
  --indent 1 > /tmp/backup_pre_import.json 2>/tmp/backup_pre_import.err

ls -la /tmp/backup_pre_import.json
head -c 150 /tmp/backup_pre_import.json   # tem que começar com "[{\n \"model\":"
```

Referência: uma base com 759 sócios/1809 dependentes gerou **965.342 bytes**.

---

## 6. Dry-run (obrigatório — não grava nada)

```bash
# Cenário A
docker exec -i "$APP" python manage.py import_socios_legado \
  --dir /tmp/legado --empresa <ID> --skip-existing --dry-run

# Cenário B (prevê a limpeza, sem apagar)
docker exec -i "$APP" python manage.py import_socios_legado \
  --dir /tmp/legado --empresa <ID> --truncate --dry-run
```

O que olhar:

| Linha | Significado |
|---|---|
| `Empresa: <nome> (id=...)` | confirma que é a empresa certa |
| `[DRY] removeria N linha(s) de <tabela>` | exatamente o que o `--truncate` apagaria |
| `cod X -> 'NOME' (id=Y, já existia)` | convênio reaproveitado **por nome** — correto |
| `cod X -> 'NOME' (criaria)` | convênio novo que será criado |
| `AVISO: convênio cod N sem descrição` | aquele sócio fica sem convênio |
| `Sócios criados: N` / `Dependentes criados: N` | quanto será inserido |
| `ATENÇÃO: N titular(es) com nome divergente` | vínculo sócio↔dependente suspeito |

**Truque de comparação:** no Cenário A o `used_*` vem pré-carregado do banco, então estatísticas
de CPF/e-mail/contrato ficam contaminadas pelos dados de lá. Para comparar com uma base limpa,
use `--dry-run --truncate` (que **não apaga** nada em dry-run) — ele zera os índices e produz
os números "puros" do arquivo.

---

## 7. Importação real

```bash
# Cenário A — complementar, idempotente
docker exec -i "$APP" python manage.py import_socios_legado \
  --dir /tmp/legado --empresa <ID> --skip-existing

# Cenário B — substituir os dados legados
docker exec -i "$APP" python manage.py import_socios_legado \
  --dir /tmp/legado --empresa <ID> --truncate
```

### Sobre `--skip-existing`

1. **Libera o bloqueio de segurança** (sem ele o comando aborta se já houver sócios);
2. **Pula** sócios já existentes — por CPF; se o CPF for placeholder/ausente, por
   `nome + data de nascimento`; e, em último caso, por nome **exclusivo** no banco;
3. Faz o mesmo com dependentes (`titular + nome + nascimento`).

É **idempotente**: rodar de novo muda zero linhas (validado localmente — 651/651 sócios e
2.078/2.078 dependentes pulados, contagens idênticas antes e depois).

Sem `--skip-existing` e sem `--truncate`, o comando **aborta**. Usar `--force` nessa situação
é perigoso: importa por cima e **duplica** as pessoas.

---

## 8. Verificação pós-importação

```bash
docker exec -i "$APP" python manage.py shell <<'EOF'
from django.apps import apps
for m in sorted(apps.get_models(), key=lambda x: x._meta.label):
    try:
        print("%-45s %d" % (m._meta.label, m.objects.count()))
    except Exception as e:
        print("%-45s ERRO %s" % (m._meta.label, e))
EOF
```

Compara com o diagnóstico do §5. Além das contagens, confira integridade:

```bash
docker exec -i "$APP" python manage.py shell <<'EOF'
from core.models import Socio, Dependente, Convenio
print("dependentes sem titular :", Dependente.objects.filter(socio_titular__isnull=True).count())
print("socios sem categoria    :", Socio.objects.filter(categoria__isnull=True).count())
print("socios sem convenio     :", Socio.objects.filter(convenio__isnull=True).count())
print()
print("=== convenios orfaos (0 socios) ===")
orph = Convenio.objects.filter(socios__isnull=True).distinct().order_by('id')
for c in orph:
    print("  id=%-3s empresa=%s %s" % (c.id, c.empresa_id, c.nome))
print("  total:", orph.count())
EOF
```

E olhe a `Amostra (dependente -> sócio)` que o próprio comando imprime no fim.

---

## 9. Dados conhecidos e pendências

| Item | Situação |
|---|---|
| Sócios sem convênio por `CodConvenio` `0`/vazio | esperado (~71) — legado sem convênio |
| **Códigos 16 e 25** | **não existem em `qryConvenios.txt`** → 4 sócios com convênio nulo (cod 16: JOSE PEREIRA S. FILHO; cod 25: IDEVAN MORREIRA GOMES, JAMES JOSÉ DE ARAUJO, RAIMUNDA OLIVEIRA SOUSA). **Decisão: aceitar o vínculo nulo.** Se um dia reexportar o Access sem filtro, rode de novo com `--skip-existing` que só o convênio é preenchido. |
| Código 49 | existe na tabela mas com descrição vazia — nenhum sócio o usa |
| 3 dependentes do cod `4996` | titular sem nome no legado — permanecem sem vínculo |
| **Convênios órfãos** | após o import, restam convênios com 0 sócios. **Pendente: confirmar com o cliente** se ainda são usados. Nome sugerido para conferência: `VALE EFETIVO`, `AVB`, `CONTRIBUINTE/EMPRESAS`, `IVANILDO`, `BOM DE BOLA`, `CONTRIB. B BRASIL`, `CONTRIB. INDIVIDUAL` — não estão no export atual, mas o export é **sabidamente incompleto** (faltam 16 e 25), então ausência no arquivo não prova que não existam no Access. |
| `media/` (20,7 MB) | fora do git e da imagem; não vem por essa rotina |

---

## 10. Reexecução e rollback

- **Reexecutar (Cenário A)** é seguro: rode o mesmo comando (`--skip-existing`).
- **Reexecutar (Cenário B)** apaga e recria — sempre faça backup antes.

**Rollback** — atenção: existem FKs **apontando para** `Socio`:

| Modelo | Campo | on_delete | Efeito no DELETE |
|---|---|---|---|
| `core.Dependente` | `socio_titular` | CASCADE | apaga junto |
| `financeiro.Mensalidade` | `socio` | **PROTECT** | **bloqueia** o DELETE |
| `financeiro.Conta` | `socio` | SET_NULL | fica nulo |
| `vendas.Venda` | `socio` | SET_NULL | fica nulo |

Ou seja, **não** basta `DELETE FROM core_socio`. A ordem correta:

```bash
# IRREVERSÍVEL — só use quando estiver ok descartar o financeiro.
docker exec -i "$MYSQL" mysql -u"$DB_USER" -p"$DB_PASSWORD" "$DB_NAME" -e "
DELETE FROM financeiro_lancamentocaixa;   -- FK OneToOne -> financeiro_conta (conta_origem_id)
DELETE FROM financeiro_conta;             -- socio_id é SET_NULL, não bloqueia
DELETE FROM financeiro_mensalidade;       -- socio_id é PROTECT  <-- o real bloqueador
DELETE FROM core_dependente;              -- cascade de core_socio
DELETE FROM core_socio;"
```

> Ordem idêntica à do `truncate()` do comando (l. 255). Convênios e categorias criados podem
> ficar — são inofensivos e reutilizados na próxima importação.
>
> Para desfazer de verdade, use o `backup_pre_import.json` do §5 (`loaddata`), que restaura
> `pk` e FKs originais.

---

## Registro da execução de 2026-11-29 (Cenário B, produção)

| | Antes | Depois |
|---|---:|---:|
| `core.Socio` | 759 | **651** |
| `core.Dependente` | 1809 | **2078** |
| `core.Convenio` | 15 | **34** (7 reaproveitados + 19 criados) |
| `financeiro.Mensalidade` | 43 | **0** |
| `financeiro.LancamentoCaixa` | 3 | **0** |

Intacto e conferido: `estoque.Produto 116`, `vendas.Venda 1`, `vendas.ItemVenda 2`,
`usuarios.Usuario 3`, `auth.Permission 96`, `admin.LogEntry 11`, `sessions.Session 27`,
`financeiro.Caixa 4`, `financeiro.PlanoDeContas 7`, `formas_pagamento 17`, `core.Empresa 3`,
`core.CategoriaSocio 6`, `core.ConfiguracaoSistema 4`.

Resultado: **0 erros**, **0 divergências de nome**, `dependentes sem titular = 0`,
`socios sem categoria = 0`.

Empresa em produção: **id=1 → AERCA** (as demais, `SIMPRA` e `IVC SOFTHOUSE`, sem dado
relevante — a `IVC SOFTHOUSE` tinha 1 sócio, que foi apagado pelo truncate conforme autorizado).

---

## Resumo de uma linha

```bash
docker exec -i "$APP" python manage.py import_socios_legado --dir /tmp/legado --empresa <ID> --skip-existing --dry-run
docker exec -i "$APP" python manage.py import_socios_legado --dir /tmp/legado --empresa <ID> --skip-existing
```
