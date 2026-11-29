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

### 2.1 Identificar o container CERTO (obrigatório — não use grep solto)

Essa VPS roda **~33 containers** (Coolify hospeda vários projetos). Um `grep` solto em
`docker ps` apontou `APP` para o container **errado** (`e-financeiro-app`) e o resultado foi:

- `ImportError: cannot import name 'Convenio' from 'core.models'` — model que **existe** no repo;
- mensagem de startup que não é a nossa (`O Django está rodando em: /app`) — não há essa
  string em lugar nenhum deste projeto;
- `21 objects imported` em vez de **24** — outro conjunto de models;
- os 3 `.txt` **com CPF** copiados para o `/tmp` de outro aplicativo.

**Não confie no grep.** Confirme pelo arquivo que só o nosso projeto tem:

```bash
for c in $(docker ps --format '{{.Names}}'); do
  if docker exec "$c" sh -c 'test -f /app/socios/management/commands/import_socios_legado.py' 2>/dev/null; then
    echo ">>> ESSE     $c"
  else
    echo "     outro   $c"
  fi
done
export APP="<nome do ESSE>"
```

Sintomas de container errado: startup estranha, contagem de `objects imported` diferente,
`ImportError` de model que existe no repo — e `ls -la /tmp/legado` mostrando os nossos
arquivos dentro de um app alheio. Se acontecer, **limpe o `/tmp/legado` do app errado**
(peça autorização antes — é `rm` em container de terceiros).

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

| Exportação | Arquivo | Bytes | Linhas **físicas** | Linhas **lógicas** (CSV) |
|---|---|---:|---:|---:|
| 1ª (28/11) | qrySociosTxt.txt | 178062 | 935 | 657 |
| 1ª | qryDependentes.txt | 192880 | 2092 | 2084 |
| 1ª | qryConvenios.txt | 971 | 44 | 43 |
| **2ª (29/11)** | qrySociosTxt.txt | **209134** | **882** | **803** |
| **2ª** | qryDependentes.txt | **186341** | **1923** | **1908** |
| **2ª** | qryConvenios.txt | **565** | **24** | **23** |

> As linhas físicas são **maior** que as lógicas porque os campos entre aspas contêm quebras
> de linha (endereços). Por isso a conferência correta é o **tamanho em bytes**, não `wc -l`
> contra a contagem de registros.

> ⚠️ **O export de convênios é o que mais muda sem avisar.** Na 2ª exportação ele encolheu
> de 43 para 23 linhas **e os códigos foram renumerados no Access** (`3` deixou de ser
> `VALE S/A.` e passou a ser `VALE EFETIVO`; `9` deixou de ser `GUSA` e virou `AVB`; `32`
> deixou de ser `QUEIROZ GALVÃO` e virou `CONTRIBUINTE/EMPRESAS`; surgiram `66`–`69`).
> Consequências práticas: (a) o mapa código→nome **tem** que ser o do export vigente, nunca o
> anterior; (b) os convênios já gravados na VPS ficam **defasados** — nesse caso é melhor
> zerar a tabela (§4.1) do que reaproveitar por nome. **Sempre reexporte os 3 arquivos
> juntos**, e confira depois se todo `CodConvenio` usado nos sócios tem linha no arquivo de
> convênios.

**Os 3 arquivos são obrigatórios.** Sem `qryConvenios.txt` o comando aborta; se a descrição
de um código faltar, aquele sócio recebe convênio `NULL` (reportado como `AVISO`).

### 4.1 Zerar os convênios antes do import (quando o legado foi reorganizado)

O `--truncate` **não** apaga `core_convenio` — ele reaproveita por nome. Isso é bom quando o
legado não mudou, e ruim quando os códigos foram renumerados: sobrariam convênios antigos como
órfãos nos dropdowns.

Nada bloqueia esse `DELETE` — o único FK que aponta para `Convenio` é `Socio.convenio`, com
`SET_NULL` (o sócio atual fica sem convênio, mas ele é apagado logo em seguida):

```bash
docker exec -i "$APP" python manage.py shell <<'EOF'
from core.models import Convenio
print("convenios empresa 1:", Convenio.objects.filter(empresa__id=1).count())
print("apagado:", Convenio.objects.filter(empresa__id=1).delete())
print("restantes global:", Convenio.objects.count())
EOF
```

**Ordem correta:** backup → apagar convênios → dry-run → importar. Assim o dry-run mostra
`criaria` em vez de `já existia` e prevê exatamente o resultado final. Fazer isso também
resolve de uma vez qualquer pendência de convênio órfão.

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
  core.socio core.dependente core.convenio core.categoriasocio \
  financeiro.mensalidade financeiro.conta financeiro.lancamentocaixa \
  --indent 1 > /tmp/backup_pre_import.json 2>/tmp/backup_pre_import.err

ls -la /tmp/backup_pre_import.json
grep -c Traceback /tmp/backup_pre_import.err || true   # tem que dar 0

# /tmp não sobrevive a reboot — mova já para um local permanente
mkdir -p /root/backups && mv /tmp/backup_pre_import*.json /root/backups/
ls -la /root/backups/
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

## 9. Dados conhecidos e pós-importação (estado após a 2ª execução, 29/11)

| Item | Situação |
|---|---|
| Sócios sem convênio | **76** = 67 com `CodConvenio` `0`/vazio (o legado já não tinha convênio) + 9 com código apagado no Access. **Decisão do cliente: aceitar o vínculo nulo.** |
| **Códigos `6`, `16`, `25`, `28`, `46`, `63`** | **não existem em `qryConvenios.txt`** → 9 sócios sem convênio (1+1+2+3+1+1). Códigos `16` e `25` faltavam já no export da 1ª; `6`, `28`, `46`, `63` (VENEER LINE, PINDARÉ/ENERGIA VERDE, TRANSNORTE, C.F AQUA SHOW) **existiam e foram apagados** — cenário provável: o cliente limpou convênios no Access e os sócios ficaram com código órfão. Se algum dia o Access mostrar esses convênios de novo, reexporte os 3 arquivos **juntos** e rode `--truncate` (não `--skip-existing`, que congelaria os dados velhos). |
| Código 49 | existe na tabela mas com descrição vazia — nenhum sócio o usa |
| 11 sócios sem nome | pulados de propósito; 11 dependentes deles também ficaram de fora (`Matricula=0` no export) |
| 3 dependentes do cod `4996` | titular sem nome no legado — permanecem sem vínculo |
| **Convênios órfãos** | **RESOLVIDO** — na 2ª execução a tabela foi zerada e recriada (§4.1): agora há **13 convênios na empresa 1, todos com ≥1 sócio** (órfãos = 0). A pendência anterior (`IVANILDO`, `BOM DE BOLA`, `CONTRIB. B BRASIL` etc.) deixou de existir. |
| Categorias não usadas | `id=5 NÃO SÓCIO` e `id=7 PRINCIPAL` ficam com 0 sócios — são legadas, não criar de novo |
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

## Registro da 1ª execução — 2026-11-29 (Cenário B, produção)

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

## Registro da 2ª execução — 2026-11-29 à tarde (Cenário B, reimport)

O cliente mexeu no Access depois da 1ª exportação. Como `--skip-existing` **pularia** os
sócios já existentes mantendo os dados antigos deles, o cenário correto é de novo o **B**:
apagar e reimportar o estado atual do legado.

Sequência executada (inclui o §4.1, que não existia na 1ª rodada):

1. reexportar os 3 `.txt` no Access · 2. identificar o container certo (§2.1 — o grep havia
   apontado para outro app) · 3. subir e conferir bytes **209134 / 186341 / 565** ·
4. backup para `/root/backups` · 5. **apagar os convênios da empresa 1** ·
6. dry-run (bateu 100% com a previsão local) · 7. import real.

| | Antes | Depois |
|---|---:|---:|
| `core.Socio` | 651 | **792** |
| `core.Dependente` | 2078 | **1884** |
| `core.Convenio` (empresa 1) | 33 | **13** (zerados e recriados) |
| `core.Convenio` (global) | 34 | **14** (13 + 1 da empresa 3) |
| `core.CategoriaSocio` | 6 | **6** (nenhuma nova) |
| `financeiro.Mensalidade` / `Conta` / `LancamentoCaixa` | 0/0/0 | **0/0/0** |

Distribuição final — **716** com convênio + **76** sem = 792:

`AVB 500` · `VALE EFETIVO 66` · `VIENA 48` · `C.A AQUA SHOW 37` · `TENISTAS AERCA 20` ·
`VALE CONTRIBUINTE 16` · `FUNCIONARIOS 15` · `CONTRIB. FAMILIAR 9` ·
`CONTRIB. INDIVIDUAL 1` · `CONTRIBUINTE/EMPRESAS 1` · `DADOS ESC. DE CONTABILIDADE 1` ·
`HONORARIO 1` · `POLICIA MILITAR 1`

Categorias: `CONTRIBUINTE 475` · `CONVENIO 181` · `Isento / Cortesia 133` · `FUNCIONARIO 3`

**A previsão local bateu com o banco em TODOS os indicadores** — 792/1884/14/6/76 órfãos=0 —
e as 5 unicidades (`cpf`, `num_registro`, `num_contrato`, `email`, CPF de dependentes)
fecharam em **0**. Intactos: `estoque.Produto 116`, `vendas.Venda 1`, `vendas.ItemVenda 2`,
`usuarios.Usuario 3`, `formas_pagamento 17`, `financeiro.Caixa 4`,
`financeiro.PlanoDeContas 7`, `core.Empresa 3`, `core.ConfiguracaoSistema 4`.
O `--truncate` só nomeia `financeiro_lancamentocaixa`, `financeiro_mensalidade`,
`financeiro_conta`, `core_dependente`, `core_socio` — nenhum outro modelo é tocado.

Pendência da 1ª rodada (**7 convênios órfãos aguardando o cliente**) **encerrada** — a
zeragem do §4.1 eliminou a questão sem precisar consultar ninguém.

---

## Resumo de uma linha

```bash
docker exec -i "$APP" python manage.py import_socios_legado --dir /tmp/legado --empresa <ID> --skip-existing --dry-run
docker exec -i "$APP" python manage.py import_socios_legado --dir /tmp/legado --empresa <ID> --skip-existing
```
