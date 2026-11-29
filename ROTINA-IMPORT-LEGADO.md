# Rotina de importação do sistema legado (Access) para a VPS — sem dump

> Objetivo: inserir **Sócios**, **Dependentes**, **Convênios** e **Categorias** direto no MySQL
> de produção, **sem gerar/aplicar dump** e sem arriscar os dados financeiros que já existem lá.

O comando é `socios/management/commands/import_socios_legado.py` (versionado no repositório,
portanto já dentro da imagem do container após o deploy).

---

## 1. Premissas

- Os 3 exports `.txt` do Access **não são versionados** (contêm CPF). Eles são copiados para a
  VPS **na mão** e nunca entram no git nem na imagem Docker.
- Nada de `--truncate` na VPS: esse flag apaga `financeiro_lancamentocaixa`,
  `financeiro_mensalidade`, `financeiro_conta`, `core_dependente` e `core_socio`.
- Convênio e Categoria **não dependem de ID**: o comando resolve `CodConvenio` → descrição
  (em `qryConvenios.txt`) → procura pelo **nome** no banco de destino e reusa o que já existir.
  IDs diferentes entre bancos não afetam o vínculo.

---

## 2. Descobrir os nomes dos containers

Na VPS:

```bash
docker ps --format 'table {{.Names}}\t{{.Image}}'
```

Anotar:

- `APP` — container do Django (imagem `coolify/...:...` ou `e-clubecampestre`)
- `MYSQL` — container do MySQL

E, no painel do Coolify, anotar `DB_USER`, `DB_PASSWORD`, `DB_NAME` (o `.env.example` mostra
os nomes das variáveis; os valores estão no painel).

---

## 3. Descobrir o `id` da empresa

O comando usa `--empresa` (padrão `1`). Se na VPS a empresa não for a `1`, **os dados vão
para a empresa errada**. Conferir sempre:

```bash
docker exec -i "$MYSQL" mysql -u"$DB_USER" -p"$DB_PASSWORD" "$DB_NAME" \
  -e "SELECT id, nome FROM core_empresa;"
```

---

## 4. Subir os 3 arquivos para o container

No **seu PC**, a partir da pasta `e-clubecampestre-multi` (onde estão os exports):

```powershell
$APP = "<nome_do_container_app>"
scp qrySociosTxt.txt qryDependentes.txt qryConvenios.txt user@servidor:/tmp/
docker cp qrySociosTxt.txt  "$APP":/tmp/legado/qrySociosTxt.txt
docker cp qryDependentes.txt "$APP":/tmp/legado/qryDependentes.txt
docker cp qryConvenios.txt   "$APP":/tmp/legado/qryConvenios.txt
```

> `docker cp` não precisa que a pasta exista antes. Os arquivos são efêmeros (somem quando o
> container é recriado no próximo deploy) — para uma importação única isso é desejável.
>
> **Importante:** os 3 arquivos são obrigatórios. Sem `qryConvenios.txt` todos os vínculos de
> convênio viram `NULL` (o comando aborta com "Arquivo de convênios não encontrado").

---

## 5. Dry-run (obrigatório — não grava nada)

```bash
docker exec -i "$APP" python manage.py import_socios_legado \
  --dir /tmp/legado --empresa <ID_DA_EMPRESA> --dry-run
```

O que olhar na saída:

| Linha | Significado |
|---|---|
| `Empresa: <nome> (id=...)` | confirma que é a empresa certa |
| `cod X -> 'NOME' (id=Y, já existia)` | convênio reaproveitado **por nome** — correto |
| `cod X -> 'NOME' (criaria)` | convênio novo que será criado na VPS |
| `--skip-existing: N CPFs ...` | quantos sócios já existem lá |
| `Sócios criados: N` | quanto será inserido |
| `ATENÇÃO: N titular(es) com nome divergente` | vínculo sócio↔dependente suspeito |

Confira também o resumo de categorias (`cod N -> 'NOME'`): as categorias legadas
(`PADRAO`, `CONTRIBUINTE`, `CONVENIO`, `FUNCIONARIO`, `NÃO SÓCIO`, `Isento / Cortesia`) serão
criadas se ainda não existirem lá — inclusive se o `populate_db.py` já tiver criado
`Básico`/`Familiar`/`Premium`. Não é conflito, apenas categorias diferentes lado a lado.

---

## 6. Importação real

```bash
docker exec -i "$APP" python manage.py import_socios_legado \
  --dir /tmp/legado --empresa <ID_DA_EMPRESA> --skip-existing
```

`--skip-existing` faz três coisas:

1. **Libera o bloqueio de segurança** (o comando normalmente aborta se já houver sócios e
   `--truncate` não foi dado);
2. **Pula** sócios já existentes — por CPF; se o CPF for placeholder/ausente, por
   `nome + data de nascimento`; e, em último caso, por nome **exclusivo** no banco;
3. Faz o mesmo com dependentes (`titular + nome + nascimento`).

Resultado: é **idempotente** — rodar de novo muda zero linhas (validado localmente:
651/651 sócios e 2.078/2.078 dependentes pulados, contagens idênticas antes e depois).

---

## 7. Verificação pós-importação

```bash
docker exec -i "$MYSQL" mysql -u"$DB_USER" -p"$DB_PASSWORD" "$DB_NAME" -e "
SELECT COUNT(*) socios            FROM core_socio;
SELECT COUNT(*) dependentes       FROM core_dependente;
SELECT COUNT(*) convenios         FROM core_convenio;
SELECT COUNT(*) categorias        FROM core_categoriasocio;
SELECT COUNT(*) socios_sem_conv  FROM core_socio WHERE convenio_id IS NULL;
SELECT COUNT(*) sem_titular      FROM core_dependente WHERE socio_titular_id IS NULL;"
```

Conferir também as amostras impressas pelo próprio comando no fim da execução
(`Amostra (dependente -> sócio)`).

---

## 8. Dados conhecidos e pendências

| Item | Situação |
|---|---|
| Sócios sem convênio por `CodConvenio` `0`/vazio | esperado (~71) — legado sem convênio |
| **Códigos 16 e 25** | **não existem em `qryConvenios.txt`** → 4 sócios ficam com convênio nulo (1 sócio no 16, 3 no 25). **Decisão: aceitar o vínculo nulo** (não bloqueia a importação; se um dia reexportar o Access sem filtro, é só rodar de novo com `--skip-existing` que só o convênio é preenchido). |
| Código 49 | existe na tabela mas com descrição vazia — nenhum sócio o usa, sem efeito |
| 3 dependentes do cod `4996` | titular sem nome no legado — permanecem sem vínculo |
| `media/` (20,7 MB) | fora do git e da imagem; não vem por essa rotina |

---

## 9. Reexecução e rollback

- **Reexecutar** é seguro: rode o mesmo comando de novo (`--skip-existing`).
- **Rollback** — atenção: existem FKs **apontando para** `Socio`:

  | Modelo | Campo | on_delete | Efeito no DELETE |
  |---|---|---|---|
  | `core.Dependente` | `socio_titular` | CASCADE | apaga junto |
  | `financeiro.Mensalidade` | `socio` | **PROTECT** | **bloqueia** o DELETE |
  | `financeiro.Conta` | `socio` | SET_NULL | fica nulo |
  | `vendas.Venda` | `socio` | SET_NULL | fica nulo |

  Ou seja, **não** basta `DELETE FROM core_socio`: o `Mensalidade.socio` com **PROTECT**
  bloqueia. A ordem mínima correta é:

```bash
# IRREVERSÍVEL — só use logo após a importação, antes de gerar cobranças.
# Os dois primeiros só são necessários se você também quiser apagar Conta/Lançamento.
docker exec -i "$MYSQL" mysql -u"$DB_USER" -p"$DB_PASSWORD" "$DB_NAME" -e "
DELETE FROM financeiro_lancamentocaixa;   -- FK OneToOne -> financeiro_conta (conta_origem_id)
DELETE FROM financeiro_conta;             -- socio_id é SET_NULL, não bloqueia
DELETE FROM financeiro_mensalidade;       -- socio_id é PROTECT  <-- o real bloqueador
DELETE FROM core_dependente;              -- cascade de core_socio
DELETE FROM core_socio;"
```

  > Ordem idêntica à do `truncate()` do comando (l. 255). Convênios e categorias criados
  > podem ficar — são inofensivos e reutilizados na próxima importação.
  >
  > Se o único objetivo for desfazer o vínculo de convênios, não faça rollback: basta corrigir
  > `core_socio.convenio_id` (é `SET_NULL`, não há proteção).

---

## Resumo de uma linha

```bash
docker exec -i "$APP" python manage.py import_socios_legado --dir /tmp/legado --empresa <ID> --dry-run
docker exec -i "$APP" python manage.py import_socios_legado --dir /tmp/legado --empresa <ID> --skip-existing
```
