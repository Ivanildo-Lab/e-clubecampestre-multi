# -*- coding: utf-8 -*-
"""
Importa sócios e dependentes do sistema legado (exports .txt em cp1252, separados por ';').

Uso (local):
  python manage.py import_socios_legado --dry-run --truncate   # só mostra o que faria
  python manage.py import_socios_legado --truncate             # limpa e importa de verdade

Uso (VPS, banco em produção, sem --truncate):
  python manage.py import_socios_legado --dir /tmp/legado --dry-run
  python manage.py import_socios_legado --dir /tmp/legado --skip-existing

Sobre a ligação Sócio -> Convênio / Categoria:
  O export traz APENAS o código legado (CodConvenio / CodCategoria) — nunca um ID do banco.
  O comando resolve código -> descrição (qryConvenios.txt / tabela CAT_NAMES), procura o
  convênio/categoria pelo NOME no banco de DESTINO (escopo da empresa) e reusa o que já
  existir, criando só os que faltarem. IDs diferentes entre bancos não afetam o vínculo.
  Atenção: códigos sem linha/descrição no export de convênios viram vínculo nulo (reportado).

Sobre a ligação Sócio -> Dependente:
  O export de dependentes TÉM a coluna CodCliente, que corresponde ao CodCliente do
  export de sócios. Como o Django gera IDs novos (autoincrement) e não guarda o código
  legado, o comando monta em memória o mapa CodCliente -> Sócio recém-criado e usa esse
  mapa para vincular cada dependente. O nome do titular (NomeSocio) é conferido contra o
  nome do sócio como validação, e serve como fallback de vínculo quando o código não é
  encontrado (nomes duplicados não caem no fallback, por segurança).

Limpeza (--truncate), nesta ordem:
  financeiro_lancamentocaixa -> financeiro_mensalidade -> financeiro_conta
  -> core_dependente -> core_socio
  (Mensalidade tem FK PROTECT para Socio; Conta e Venda usam SET_NULL e são tratados
   pelo próprio Django ao apagar os sócios.)
"""

import csv
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime, date
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import CategoriaSocio, Convenio, Dependente, Empresa, Socio
from financeiro.models import Conta, LancamentoCaixa, Mensalidade

# Pasta padrão dos exports (pasta do projeto multi, onde os .txt foram gerados).
# Na VPS essa pasta não existe: use --dir /tmp/legado (ou qualquer outra pasta).
DEFAULT_DIR = Path(r"F:\HD 1tb\Dados\Projetos\Desnvolvimento com IA\e-clubecampestre-multi")
FILE_SOCIOS = "qrySociosTxt.txt"
FILE_DEPS = "qryDependentes.txt"
FILE_CONV = "qryConvenios.txt"

# CodCategoria legado -> nome da categoria (todas já existem no banco, empresa 1)
CAT_NAMES = {
    "0": "Isento / Cortesia",
    "1": "PADRAO",
    "2": "CONTRIBUINTE",
    "3": "CONVENIO",
    "4": "FUNCIONARIO",
    "5": "NÃO SÓCIO",
}

ESTADO_CIVIL_MAP = {"0": "", "1": "SOLTEIRO", "2": "CASADO", "3": "DIVORCIADO",
                    "4": "VIUVO", "5": "UNIAO", "": ""}
SITUACAO_MAP = {"1": "ATIVO", "0": "INATIVO", "2": "SUSPENSO", "3": "CANCELADO"}

# Parentesco legado -> escolha do modelo Dependente.TipoParentesco
CONJUGE_WORDS = {"ESPOSA", "ESPOSO", "EPOSA", "ESPOSOS", "ESPOPSA", "CONJUGUE",
                 "COJUGUE", "COMPANHEIRO", "COMPANHEIRA"}
FILHO_WORDS = {"FILHO", "FILHA", "FILHAN", "FIHLA", "FLHA", "FILA", "FIHLO", "FLHO",
               "FILHO,", "FILHA3", "ENTEADO", "ENTEADA", "ENTIADA", "ENTIADO"}
PAI_WORDS = {"PAI", "PADRASTO", "PADASTRO"}
MAE_WORDS = {"MAE", "MÃE"}


def parse_date(value):
    if not value:
        return None
    v = value.strip()
    if not v or v in ("0", "00/00/0000"):
        return None
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def clean_cpf(value):
    """Retorna o CPF formatado ou None se inválido."""
    if not value:
        return None
    digits = re.sub(r"\D", "", value)
    if len(digits) != 11 or digits == digits[0] * 11:
        return None
    return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"


def clean_cep(value):
    if not value:
        return ""
    digits = re.sub(r"\D", "", value)
    if len(digits) == 8:
        return f"{digits[:5]}-{digits[5:]}"
    return value.strip()[:9]


def norm(value):
    """Normaliza para comparação: espaços colapsados + maiúsculas."""
    return " ".join((value or "").split()).upper()


def norm_key(value):
    """Igual a norm(), mas sem acentos (para bater nomes de categoria/convênio)."""
    v = norm(value)
    return "".join(c for c in unicodedata.normalize("NFD", v)
                   if unicodedata.category(c) != "Mn")


def map_parentesco(raw):
    r = norm(raw).rstrip(",. ")
    if not r:
        return "OUTRO"
    if r in CONJUGE_WORDS:
        return "CONJUGE"
    if r in FILHO_WORDS:
        return "FILHO"
    if r in PAI_WORDS:
        return "PAI"
    if r in MAE_WORDS:
        return "MAE"
    return "OUTRO"


class SocioFake:
    """Usado em dry-run para simular o sócio criado sem tocar no banco."""

    def __init__(self, nome, num_registro):
        self.nome = nome
        self.num_registro = num_registro
        self.id = None


class Command(BaseCommand):
    help = ("Importa sócios e dependentes do legado (exports .txt) e, com --truncate, "
            "limpa tabelas de sócios, dependentes e financeiro antes.")

    def add_arguments(self, parser):
        parser.add_argument('--dir', default=None,
                            help='Pasta contendo os 3 exports .txt (sobrepõe os caminhos padrão). '
                                 'Útil na VPS: --dir /tmp/legado')
        parser.add_argument('--file', default=None, help='Caminho do export de sócios')
        parser.add_argument('--dep-file', default=None, help='Caminho do export de dependentes')
        parser.add_argument('--conv-file', default=None, help='Caminho do export de convênios')
        parser.add_argument('--empresa', type=int, default=1, help='ID da empresa (padrão: 1)')
        parser.add_argument('--dry-run', action='store_true', help='Não grava nada, só relata')
        parser.add_argument('--truncate', action='store_true',
                            help='Limpa lancamentos, mensalidades, contas, dependentes e sócios antes')
        parser.add_argument('--skip-dependentes', action='store_true', help='Importa só os sócios')
        parser.add_argument('--skip-existing', action='store_true',
                            help='Pula sócios/dependentes que já existem no banco de destino '
                                 '(por CPF, ou por nome+nascimento quando não houver CPF). '
                                 'Uso recomendado em banco de produção, sem --truncate.')
        parser.add_argument('--limit', type=int, default=None, help='Limita nº de sócios (teste)')
        parser.add_argument('--force', action='store_true',
                            help='Permite rodar sem --truncate mesmo com dados já existentes')

    # ------------------------------------------------------------------ #
    @staticmethod
    def _resolve_paths(options):
        """Preenche file/dep-file/conv-file a partir de --dir quando não informados."""
        base = Path(options['dir']) if options['dir'] else DEFAULT_DIR
        for key, fname in (('file', FILE_SOCIOS), ('dep_file', FILE_DEPS), ('conv_file', FILE_CONV)):
            if not options.get(key):
                options[key] = str(base / fname)
        return options

    def handle(self, *args, **options):
        self._utf8_stdout()
        dry = options['dry_run']
        empresa_id = options['empresa']
        options = self._resolve_paths(options)

        if dry:
            self.stdout.write(self.style.WARNING("MODO DRY-RUN: nada será gravado"))

        try:
            empresa = Empresa.objects.get(id=empresa_id)
        except Empresa.DoesNotExist:
            self.stderr.write(f"Empresa id={empresa_id} não encontrada")
            return
        self.stdout.write(f"Empresa: {empresa.nome} (id={empresa.id})")

        # Aviso de segurança: rodar sem truncate em banco populado duplicaria pessoas
        if not options['truncate'] and not dry:
            existentes = Socio.objects.filter(empresa=empresa).count()
            if existentes and not (options['force'] or options['skip_existing']):
                self.stderr.write(self.style.ERROR(
                    f"Existem {existentes} sócios e --truncate não foi informado. "
                    "Use --truncate (limpa e importa), --skip-existing (importa só o que falta) "
                    "ou --force (importa por cima, pode duplicar)."))
                return

        # 1. Limpeza
        if options['truncate']:
            self.truncate(dry)

        # 2. Lê exports
        rows_socios = self.read_csv(options['file'], "sócios")
        rows_deps = [] if options['skip_dependentes'] else self.read_csv(options['dep_file'], "dependentes")
        if rows_socios is None or rows_deps is None:
            return
        if options['limit']:
            rows_socios = rows_socios[:options['limit']]
        self.stdout.write(f"Sócios no arquivo: {len(rows_socios)} | Dependentes no arquivo: {len(rows_deps)}")

        # 3. Categorias e convênios
        cat_map = self.build_categorias(empresa, rows_socios, dry)
        conv_map = self.build_convenios(empresa, rows_socios, options['conv_file'], dry)

        # 4. Sócios (monta CodCliente -> Sócio)
        cod_map, stats = self.import_socios(empresa, rows_socios, cat_map, conv_map, dry,
                                            wipe=options['truncate'],
                                            skip_existing=options['skip_existing'])

        # 5. Dependentes (usa o mapa + validação/fallback por nome)
        if rows_deps:
            self.import_dependentes(cod_map, rows_deps, dry, stats,
                                    skip_existing=options['skip_existing'])

        # 6. Resumo
        self.report(stats, dry)

    # ------------------------------------------------------------------ #
    def _utf8_stdout(self):
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass

    def read_csv(self, path, label):
        try:
            with open(path, 'r', encoding='cp1252', newline='') as f:
                return list(csv.DictReader(f, delimiter=';'))
        except FileNotFoundError:
            self.stderr.write(f"Arquivo de {label} não encontrado: {path}")
            return None

    def truncate(self, dry):
        """Remove movimentos financeiros, dependentes e sócios (nesta ordem)."""
        alvos = [
            ("financeiro_lancamentocaixa", LancamentoCaixa),
            ("financeiro_mensalidade", Mensalidade),
            ("financeiro_conta", Conta),
            ("core_dependente", Dependente),
            ("core_socio", Socio),
        ]
        self.stdout.write("\n--- Limpeza de tabelas (--truncate) ---")
        for nome, model in alvos:
            n = model.objects.count()
            if dry:
                self.stdout.write(f"  [DRY] removeria {n} linha(s) de {nome}")
            else:
                if n:
                    with transaction.atomic():
                        model.objects.all().delete()
                self.stdout.write(f"  {nome}: {n} linha(s) removida(s)")

    # --------------------------- categorias ---------------------------- #
    def build_categorias(self, empresa, rows, dry):
        self.stdout.write("\n--- Categorias ---")
        needed = sorted(set((r.get('CodCategoria') or '').strip() or '0' for r in rows))
        existentes = {norm_key(c.nome): c for c in CategoriaSocio.objects.filter(empresa=empresa)}
        cat_map = {}
        for cod in needed:
            nome = CAT_NAMES.get(cod)
            if not nome:
                self.stdout.write(f"  AVISO: CodCategoria '{cod}' desconhecida -> usará fallback")
                cat_map[cod] = next(iter(existentes.values()), None)
                continue
            cat = existentes.get(norm_key(nome))
            if cat:
                self.stdout.write(f"  cod {cod} -> '{cat.nome}' (id={cat.id}, já existia)")
            elif dry:
                self.stdout.write(f"  [DRY] criaria categoria '{nome}' (cod {cod})")
                cat_map[cod] = None
            else:
                cat = CategoriaSocio.objects.create(
                    empresa=empresa, nome=nome, valor_mensalidade=0, dia_vencimento=10,
                    descricao=f'Importada do legado (cod {cod})')
                self.stdout.write(f"  cod {cod} -> '{nome}' (id={cat.id}, criada)")
            cat_map[cod] = cat
        return cat_map

    # ---------------------------- convênios ---------------------------- #
    def build_convenios(self, empresa, rows, conv_file, dry):
        self.stdout.write("\n--- Convênios ---")
        desc_by_code = {}
        try:
            with open(conv_file, 'r', encoding='cp1252', newline='') as f:
                for r in csv.DictReader(f, delimiter=';'):
                    desc_by_code[(r.get('CodConvenio') or '').strip()] = (r.get('DescricaoConvenio') or '').strip()
        except FileNotFoundError:
            self.stderr.write(f"Arquivo de convênios não encontrado: {conv_file}")

        needed = sorted(set((r.get('CodConvenio') or '').strip() for r in rows))
        existentes = {norm_key(c.nome): c for c in Convenio.objects.filter(empresa=empresa)}
        conv_map = {}
        for cod in needed:
            if cod in ('', '0'):
                conv_map[cod] = None
                continue
            desc = desc_by_code.get(cod, '')
            if not desc:
                self.stdout.write(f"  AVISO: convênio cod {cod} sem descrição no export -> vínculo nulo")
                conv_map[cod] = None
                continue
            conv = existentes.get(norm_key(desc))
            if conv:
                self.stdout.write(f"  cod {cod} -> '{conv.nome}' (id={conv.id}, já existia)")
            elif dry:
                self.stdout.write(f"  [DRY] criaria convênio '{desc}' (cod {cod})")
                conv_map[cod] = None
            else:
                conv = Convenio.objects.create(empresa=empresa, nome=desc,
                                               empresa_contato='', telefone_contato='')
                self.stdout.write(f"  cod {cod} -> '{desc}' (id={conv.id}, criado)")
            conv_map[cod] = conv
        return conv_map

    # ----------------------------- sócios ------------------------------ #
    def import_socios(self, empresa, rows, cat_map, conv_map, dry, wipe=False, skip_existing=False):
        """
        wipe=True: as tabelas serão (ou já foram) limpas, então unicidades não precisam
        considerar registros antigos — assim o dry-run reporta os mesmos números do run real.

        skip_existing=True: pula linhas cujo CPF (ou nome+nascimento, se sem CPF) já existe
        na empresa — importa só o que falta, sem duplicar, sem --truncate.
        """
        self.stdout.write("\n--- Sócios ---")
        stats = Counter()
        if wipe:
            used_num, used_cpf, used_email, used_contrato = set(), set(), set(), set()
        else:
            used_num = set(Socio.objects.filter(empresa=empresa).values_list('num_registro', flat=True))
            used_cpf = set(re.sub(r'\D', '', c) for c in
                           Socio.objects.filter(empresa=empresa).exclude(cpf='').values_list('cpf', flat=True))
            used_email = set(Socio.objects.filter(empresa=empresa).exclude(email='').exclude(email__isnull=True)
                             .values_list('email', flat=True))
            used_contrato = set(Socio.objects.filter(empresa=empresa).exclude(num_contrato__isnull=True)
                                .values_list('num_contrato', flat=True))

        # Índice de existentes para --skip-existing (CPF normalizado, nome+nasc e nome único)
        existentes_cpf, existentes_nome, existentes_sozinho = {}, {}, {}
        if skip_existing and not wipe:
            for e in Socio.objects.filter(empresa=empresa).only('id', 'nome', 'cpf', 'data_nascimento'):
                if e.cpf:
                    existentes_cpf[re.sub(r'\D', '', e.cpf)] = e
                existentes_nome[(norm(e.nome), e.data_nascimento)] = e
            # nome sozinho só quando é exclusivo no banco (evita casar pessoa errada)
            por_nome = {}
            for e in Socio.objects.filter(empresa=empresa).only('id', 'nome'):
                por_nome.setdefault(norm(e.nome), []).append(e)
            existentes_sozinho = {k: v[0] for k, v in por_nome.items() if len(v) == 1}
            self.stdout.write(f"  --skip-existing: {len(existentes_cpf)} CPFs / "
                              f"{len(existentes_nome)} nome+nasc / "
                              f"{len(existentes_sozinho)} nome único já no banco")

        file_nums = [int(v) for v in ((r.get('NumRegistro') or '').strip() for r in rows)
                     if v.isdigit() and int(v) > 0]
        max_num = max([0] + list(used_num) + file_nums)

        cod_map = {}          # CodCliente -> Sócio (ou SocioFake em dry-run)
        nomes_vistos = Counter()

        for idx, row in enumerate(rows, start=2):
            try:
                cod = (row.get('CodCliente') or '').strip()
                nome = (row.get('NomeSocio') or '').strip()
                if not nome:
                    stats['soc_sem_nome'] += 1
                    continue

                # -- --skip-existing: já está no banco? pula (mantém cod_map p/ dependentes) --
                if skip_existing and not wipe:
                    raw_cpf = clean_cpf(row.get('CpfSocio'))
                    raw_nasc = parse_date(row.get('DataNascimentoSocio'))
                    achou = existentes_cpf.get(re.sub(r'\D', '', raw_cpf)) if raw_cpf else None
                    if achou is None and raw_nasc:
                        achou = existentes_nome.get((norm(nome), raw_nasc))
                    if achou is None:
                        # último recurso: nome exclusivo (cobre CPF placeholder + nasc ausente)
                        achou = existentes_sozinho.get(norm(nome))
                    if achou is not None:
                        stats['soc_existentes'] += 1
                        cod_map[cod] = achou
                        continue

                # -- num_registro: legado > CodCliente > sequencial --
                num = 0
                raw = (row.get('NumRegistro') or '').strip()
                if raw.isdigit() and int(raw) > 0:
                    num = int(raw)
                if num <= 0 or num in used_num:
                    alt = int(cod) if cod.isdigit() else 0
                    if alt > 0 and alt not in used_num:
                        num = alt
                        stats['num_por_codcliente'] += 1
                    else:
                        max_num += 1
                        while max_num in used_num:
                            max_num += 1
                        num = max_num
                        stats['num_sequencial'] += 1
                used_num.add(num)

                # -- num_contrato (unicidade; vazio/0 -> None) --
                nc_raw = (row.get('NumContrato') or '').strip()
                num_contrato = None
                if nc_raw.isdigit() and int(nc_raw) > 0:
                    nc = int(nc_raw)
                    if nc in used_contrato:
                        stats['contrato_duplicado'] += 1
                    else:
                        num_contrato = nc
                        used_contrato.add(nc)

                # -- categoria / convênio --
                cod_cat = (row.get('CodCategoria') or '').strip() or '0'
                categoria = cat_map.get(cod_cat) or cat_map.get('0') or next(iter(cat_map.values()), None)
                convenio = conv_map.get((row.get('CodConvenio') or '').strip())

                # -- datas --
                data_nasc = parse_date(row.get('DataNascimentoSocio')) or date(1970, 1, 1)
                if not parse_date(row.get('DataNascimentoSocio')):
                    stats['soc_nasc_padrao'] += 1
                data_adm = parse_date(row.get('DataAdmissao')) or timezone.now().date()
                if not parse_date(row.get('DataAdmissao')):
                    stats['soc_admissao_padrao'] += 1

                # -- cpf: real ou placeholder SEMCPF (unicidade garantida pelo num_registro) --
                valid_cpf = clean_cpf(row.get('CpfSocio'))
                cpf = valid_cpf
                if cpf and re.sub(r'\D', '', cpf) in used_cpf:
                    stats['cpf_duplicado'] += 1
                    cpf = None
                if cpf:
                    used_cpf.add(re.sub(r'\D', '', cpf))
                else:
                    cpf = f"SEMCPF{num:06d}"
                    stats['cpf_placeholder'] += 1

                # -- email --
                email = (row.get('email') or '').strip().lower() or None
                if email and email in used_email:
                    stats['email_duplicado'] += 1
                    email = None
                elif email:
                    used_email.add(email)

                # -- observações (mantém rastro do CPF original quando placeholder) --
                obs = (row.get('ObsSocio') or '').strip()
                cargo = (row.get('Cargosocio') or '').strip()
                if cargo:
                    obs = f"{obs}\nCargo: {cargo}".strip()
                if not valid_cpf:
                    orig = (row.get('CpfSocio') or '').strip()
                    obs = f"{obs}\nCPF original: '{orig}' -> {cpf}".strip()

                socio_data = {
                    'empresa': empresa,
                    'num_registro': num,
                    'num_contrato': num_contrato,
                    'categoria': categoria,
                    'convenio': convenio,
                    'nome': nome[:255],
                    'apelido': (row.get('Apelido') or '').strip()[:100],
                    'data_nascimento': data_nasc,
                    'cpf': cpf,
                    'rg': (row.get('RgSocio') or '').strip()[:20],
                    'nacionalidade': ((row.get('NacionalidadeSocio') or '').strip() or 'Brasileira')[:100],
                    'naturalidade': (row.get('NaturalidadeSocio') or '').strip()[:100],
                    'estado_civil': ESTADO_CIVIL_MAP.get((row.get('EstadoCivilSocio') or '').strip(), ''),
                    'profissao': (row.get('ProfissaoSocio') or '').strip()[:100],
                    'nome_pai': (row.get('NomePaiSocio') or '').strip()[:255],
                    'nome_mae': (row.get('NomeMaeSocio') or '').strip()[:255],
                    'email': email,
                    'tel_residencial': (row.get('FoneResidencial') or '').strip()[:20],
                    'tel_trabalho': '',
                    'endereco': (row.get('EnderecoResidencial') or '').strip()[:255],
                    'bairro': (row.get('BairroSocio') or '').strip()[:100],
                    'cidade': (row.get('CidadeSocio') or '').strip()[:100],
                    'estado': (row.get('EstadoSocio') or '').strip()[:2].upper(),
                    'cep': clean_cep(row.get('CepSocio')),
                    'data_admissao': data_adm,
                    'situacao': SITUACAO_MAP.get((row.get('SituacaoSocio') or '').strip(), 'ATIVO'),
                    'observacoes': obs,
                }

                if dry:
                    cod_map[cod] = SocioFake(nome, num)
                else:
                    with transaction.atomic():
                        socio = Socio.objects.create(**socio_data)
                    cod_map[cod] = socio
                nomes_vistos[norm(nome)] += 1
                stats['soc_criados'] += 1

            except Exception as exc:
                stats['soc_erros'] += 1
                if stats['soc_erros'] <= 5:
                    self.stderr.write(f"  ERRO linha {idx}: {exc}")

        # Índice de nomes únicos -> sócio (fallback de vínculo por nome)
        self.nome_index = {}
        for socio in cod_map.values():
            k = norm(socio.nome)
            if nomes_vistos[k] == 1:
                self.nome_index[k] = socio

        self.stdout.write(
            f"Sócios: {stats['soc_criados']} criados, {stats['soc_sem_nome']} pulados (sem nome), "
            f"{stats['soc_erros']} erro(s)")
        if stats['soc_existentes']:
            self.stdout.write(self.style.NOTICE(
                f"  já existentes (pulados por --skip-existing): {stats['soc_existentes']}"))
        if stats['num_por_codcliente'] or stats['num_sequencial']:
            self.stdout.write(f"  num_registro gerado: {stats['num_por_codcliente']} pelo CodCliente, "
                              f"{stats['num_sequencial']} sequencial")
        if stats['cpf_placeholder']:
            self.stdout.write(f"  CPF placeholder (SEMCPF...): {stats['cpf_placeholder']}")
        extras = [
            ("CPF duplicado no arquivo (virou placeholder)", stats['cpf_duplicado']),
            ("num_contrato duplicado (ignorado)", stats['contrato_duplicado']),
            ("e-mail duplicado (virou nulo)", stats['email_duplicado']),
            ("data nascimento padrão 1970-01-01", stats['soc_nasc_padrao']),
            ("data admissão hoje (arquivo sem data)", stats['soc_admissao_padrao']),
        ]
        for rotulo, valor in extras:
            if valor:
                self.stdout.write(f"  {rotulo}: {valor}")
        return cod_map, stats

    # -------------------------- dependentes ---------------------------- #
    def import_dependentes(self, cod_map, rows, dry, stats, skip_existing=False):
        self.stdout.write("\n--- Dependentes ---")
        seen = set()

        # Índice de existentes para --skip-existing: (titular_id, nome, nasc)
        existentes = set()
        if skip_existing:
            # dry-run preenche o cod_map com SocioFake; só ids reais entram no filtro
            titulares_ids = [s.pk for s in cod_map.values()
                             if isinstance(s, Socio) and s.pk]
            if titulares_ids:
                existentes = set(
                    Dependente.objects.filter(socio_titular__in=titulares_ids)
                    .values_list('socio_titular_id', 'nome', 'data_nascimento')
                )
            self.stdout.write(f"  --skip-existing: {len(existentes)} dependentes já no banco "
                              "(dos titulares do mapa)")
        for idx, row in enumerate(rows, start=2):
            try:
                cod = (row.get('CodCliente') or '').strip()
                nome_dep = (row.get('Nomedep') or '').strip()
                nome_tit_arq = (row.get('NomeSocio') or '').strip()

                if not nome_dep:
                    stats['dep_sem_nome'] += 1
                    continue

                # 1) vínculo exato por CodCliente
                socio = cod_map.get(cod)
                vinculo = 'cod'
                # 2) fallback: nome do titular único (quando o código não está no mapa)
                if socio is None and nome_tit_arq:
                    socio = self.nome_index.get(norm(nome_tit_arq))
                    vinculo = 'nome' if socio is not None else None
                if socio is None:
                    stats['dep_sem_socio'] += 1
                    stats.setdefault('dep_sem_socio_cods', Counter())[cod] += 1
                    continue

                # 3) validação: nome do titular no arquivo x nome do sócio vinculado
                if nome_tit_arq:
                    if norm(nome_tit_arq) != norm(socio.nome):
                        stats['dep_nome_divergente'] += 1
                        if stats['dep_nome_divergente'] <= 5:
                            self.stdout.write(
                                f"  AVISO linha {idx}: titular '{nome_tit_arq}' != sócio '{socio.nome}' "
                                f"(cod {cod})")
                if vinculo == 'nome':
                    stats['dep_vinculo_por_nome'] += 1

                # 4) deduplicação por (titular, nome do dependente)
                chave = (cod, norm(nome_dep))
                if chave in seen:
                    stats['dep_duplicado'] += 1
                    continue
                seen.add(chave)

                data_nasc = parse_date(row.get('DatanascimentoDep')) or date(1990, 1, 1)
                if not parse_date(row.get('DatanascimentoDep')):
                    stats['dep_nasc_padrao'] += 1

                # --skip-existing: já existe este dependente neste titular? pula
                if skip_existing and (socio.id, nome_dep[:255], data_nasc) in existentes:
                    stats['dep_existentes'] += 1
                    continue

                if not dry:
                    with transaction.atomic():
                        Dependente.objects.create(
                            socio_titular=socio,
                            nome=nome_dep[:255],
                            data_nascimento=data_nasc,
                            cpf=None,
                            parentesco=map_parentesco(row.get('ParentescoDep')),
                        )
                stats['dep_criados'] += 1

            except Exception as exc:
                stats['dep_erros'] += 1
                if stats['dep_erros'] <= 5:
                    self.stderr.write(f"  ERRO linha {idx}: {exc}")

        self.stdout.write(
            f"Dependentes: {stats['dep_criados']} criados, {stats['dep_sem_socio']} sem sócio, "
            f"{stats['dep_sem_nome']} sem nome, {stats['dep_duplicado']} duplicado(s), "
            f"{stats['dep_erros']} erro(s)")
        if stats['dep_existentes']:
            self.stdout.write(self.style.NOTICE(
                f"  já existentes (pulados por --skip-existing): {stats['dep_existentes']}"))
        if stats['dep_vinculo_por_nome']:
            self.stdout.write(f"  vinculados por nome (fallback): {stats['dep_vinculo_por_nome']}")
        if stats['dep_nasc_padrao']:
            self.stdout.write(f"  data nascimento padrão 1990-01-01: {stats['dep_nasc_padrao']}")
        if stats['dep_nome_divergente']:
            self.stdout.write(self.style.WARNING(
                f"  ATENÇÃO: {stats['dep_nome_divergente']} titular(es) com nome divergente do sócio vinculado"))
        if stats['dep_sem_socio']:
            top = stats['dep_sem_socio_cods'].most_common(5)
            self.stdout.write(f"  códigos sem sócio (top 5): {dict(top)}")

    # ----------------------------- resumo ------------------------------ #
    def report(self, stats, dry):
        self.stdout.write("\n=== RESUMO ===")
        pares = [
            ("Sócios criados", stats['soc_criados']),
            ("Sócios já existentes (pulados)", stats['soc_existentes']),
            ("Sócios pulados (sem nome)", stats['soc_sem_nome']),
            ("Sócios com erro", stats['soc_erros']),
            ("Dependentes criados", stats['dep_criados']),
            ("Dependentes já existentes (pulados)", stats['dep_existentes']),
            ("Dependentes sem sócio", stats['dep_sem_socio']),
            ("Dependentes sem nome", stats['dep_sem_nome']),
            ("Dependentes duplicados", stats['dep_duplicado']),
            ("Dependentes com erro", stats['dep_erros']),
            ("Titulares com nome divergente", stats['dep_nome_divergente']),
            ("Vínculos feitos por nome (fallback)", stats['dep_vinculo_por_nome']),
        ]
        for rotulo, valor in pares:
            self.stdout.write(f"  {rotulo}: {valor}")

        if dry:
            self.stdout.write(self.style.WARNING("Dry-run: nada foi gravado."))
            return

        self.stdout.write("\n--- Verificação no banco ---")
        self.stdout.write(f"  core_socio: {Socio.objects.count()}")
        self.stdout.write(f"  core_dependente: {Dependente.objects.count()}")
        self.stdout.write(f"  core_convenio: {Convenio.objects.count()}")
        self.stdout.write(f"  core_categoriasocio: {CategoriaSocio.objects.count()}")
        self.stdout.write(f"  financeiro_mensalidade: {Mensalidade.objects.count()}")
        self.stdout.write(f"  financeiro_conta: {Conta.objects.count()}")
        self.stdout.write(f"  financeiro_lancamentocaixa: {LancamentoCaixa.objects.count()}")

        amostra = Dependente.objects.select_related('socio_titular').order_by('id')[:5]
        if amostra:
            self.stdout.write("  Amostra (dependente -> sócio):")
            for d in amostra:
                self.stdout.write(f"    {d.nome} -> {d.socio_titular.nome} "
                                  f"(matr. {d.socio_titular.num_registro})")
        self.stdout.write(self.style.SUCCESS("Importação concluída."))
