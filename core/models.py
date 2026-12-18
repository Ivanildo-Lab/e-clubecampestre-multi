# core/models.py

from django.db import models
from django.utils import timezone
from django.contrib.auth import get_user_model
import calendar
import uuid
from datetime import date


def calcular_vencimento_titulo(data_admissao, validade_meses):
    """Vencimento do título = data de admissão + validade em meses.

    Ex: 31/01 + 1 mês = 28/02 (ajusta para o último dia do mês quando
    a data de origem não existe no mês de destino).
    """
    if not data_admissao or not validade_meses:
        return None
    try:
        meses = int(validade_meses)
    except (TypeError, ValueError):
        return None
    if meses <= 0:
        return None
    mes_idx = data_admissao.month - 1 + meses
    ano = data_admissao.year + mes_idx // 12
    mes = mes_idx % 12 + 1
    dia = min(data_admissao.day, calendar.monthrange(ano, mes)[1])
    return date(ano, mes, dia)

# ==============================================================================
# MODELOS ATIVOS QUE ESTAMOS USANDO
# ==============================================================================
# Modelo de Empresa
class Empresa(models.Model):
    nome = models.CharField(max_length=255, verbose_name="Nome da Empresa")
    responsavel = models.CharField(max_length=150, blank=True, verbose_name="Responsável",null=True)
    telefone = models.CharField(max_length=20, blank=True, verbose_name="Telefone",null=True)
    endereco = models.CharField(max_length=255, blank=True, verbose_name="Endereço (Rua, Nº, Bairro)",null=True)
    cidade = models.CharField(max_length=100, blank=True, verbose_name="Cidade",null=True)
    estado = models.CharField(max_length=2, blank=True, verbose_name="UF",null=True)
    imagem_hero = models.ImageField(upload_to='hero_images/', blank=True, null=True, verbose_name="Imagem de Fundo (Landing Page)")
    logo = models.ImageField(upload_to='logos_empresas/', blank=True, null=True, verbose_name="Logotipo")
    observacoes = models.TextField(blank=True, verbose_name="Observações",null=True)

    def __str__(self):
        return self.nome
    class Meta:
        verbose_name = "Empresa"
        verbose_name_plural = "Empresas"

# Modelo para as Categorias dos Sócios
class CategoriaSocio(models.Model):
    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE)   
    nome = models.CharField(max_length=100) # unique=True foi removido
    descricao = models.TextField(blank=True, null=True)
    valor_mensalidade = models.DecimalField(
        max_digits=10, 
        decimal_places=2, 
        default=0.00,
        verbose_name="Valor da Mensalidade"
    )
    dia_vencimento = models.PositiveIntegerField(
        default=10,
        verbose_name="Dia do Vencimento",
        help_text="O dia do mês em que a mensalidade vence (ex: 10)."
    )

    # MÉTODO __str__ ADICIONADO
    def __str__(self):
        return self.nome

    class Meta:
        verbose_name = "Categoria de Sócio"
        verbose_name_plural = "Categorias de Sócios"
        # Garante que o nome da categoria seja único POR EMPRESA
        unique_together = ('empresa', 'nome')

# Modelo para os Convênios 
class Convenio(models.Model):
    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE) 
    nome = models.CharField(max_length=150) # unique=True foi removido
    empresa_contato = models.CharField(max_length=100, blank=True,null=True)
    telefone_contato = models.CharField(max_length=20, blank=True,null=True)
    valor_mensalidade = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00,
        verbose_name="Valor da Mensalidade (Convênio)",
        help_text="Valor cobrado dos sócios deste convênio. Se 0, usa o valor da categoria."
    )
    dia_vencimento = models.PositiveIntegerField(
        default=10,
        verbose_name="Dia do Vencimento",
        help_text="Dia do mês em que vence (ex: 10). Se 0, usa o da categoria."
    )

    def __str__(self):
        return self.nome

    class Meta:
        verbose_name = "Convênio"
        verbose_name_plural = "Convênios"
        # Garante que o nome do convênio seja único POR EMPRESA
        unique_together = ('empresa', 'nome')

# Modelo Principal de Sócio
class Socio(models.Model):
    class EstadoCivil(models.TextChoices):
        SOLTEIRO = 'SOLTEIRO', 'Solteiro(a)'
        CASADO = 'CASADO', 'Casado(a)'
        DIVORCIADO = 'DIVORCIADO', 'Divorciado(a)'
        VIUVO = 'VIUVO', 'Viúvo(a)'
        UNIAO_ESTAVEL = 'UNIAO', 'União Estável'
    class Situacao(models.TextChoices):
        ATIVO = 'ATIVO', 'Ativo'
        INATIVO = 'INATIVO', 'Inativo'
        SUSPENSO = 'SUSPENSO', 'Suspenso'
        CANCELADO = 'CANCELADO', 'Cancelado'
    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE) 
    num_registro = models.IntegerField(
        help_text="Registro sequencial automático (por empresa).",
        verbose_name="Registro"
    )
    matricula = models.CharField(
        max_length=20, blank=True, null=True,
        help_text="Matrícula do sócio (preenchimento manual).",
        verbose_name="Matrícula"
    )
    num_contrato = models.IntegerField(blank=True, null=True, help_text="Número do contrato, se aplicável.")
    categoria = models.ForeignKey(CategoriaSocio, on_delete=models.PROTECT, related_name='socios')
    convenio = models.ForeignKey(Convenio, on_delete=models.SET_NULL, blank=True, null=True, related_name='socios')
    nome = models.CharField(max_length=255, verbose_name="Nome Completo")
    apelido = models.CharField(max_length=100, blank=True)
    data_nascimento = models.DateField(blank=True, null=True, verbose_name="Data de Nascimento")
    cpf = models.CharField(max_length=14, unique=True, verbose_name="CPF")
    rg = models.CharField(max_length=20, blank=True, verbose_name="RG")
    nacionalidade = models.CharField(max_length=100, blank=True, default="Brasileira")
    naturalidade = models.CharField(max_length=100, blank=True, verbose_name="Cidade Natal")
    estado_civil = models.CharField(max_length=10, choices=EstadoCivil.choices, blank=True)
    profissao = models.CharField(max_length=100, blank=True)
    nome_pai = models.CharField(max_length=255, blank=True, verbose_name="Nome do Pai")
    nome_mae = models.CharField(max_length=255, blank=True, verbose_name="Nome da Mãe")
    email = models.EmailField(unique=True, blank=True, null=True)
    tel_residencial = models.CharField(max_length=20, blank=True, verbose_name="Telefone Residencial")
    tel_trabalho = models.CharField(max_length=20, blank=True, verbose_name="Telefone do Trabalho")
    endereco = models.CharField(max_length=255, blank=True, verbose_name="Endereço (Rua, Nº)")
    bairro = models.CharField(max_length=100, blank=True)
    cidade = models.CharField(max_length=100, blank=True)
    estado = models.CharField(max_length=2, blank=True, verbose_name="UF")
    cep = models.CharField(max_length=9, blank=True, verbose_name="CEP")
    data_admissao = models.DateField(default=timezone.now)
    validade_titulo = models.PositiveIntegerField(
        blank=True,
        null=True,
        verbose_name="Validade do Título (meses)",
        help_text="Prazo do título em meses, contado da data de admissão (ex: 6, 12, 24). "
                  "O número do título é o nº do contrato. Deixe vazio para títulos sem validade."
    )
    vencimento_titulo = models.DateField(
        blank=True,
        null=True,
        verbose_name="Vencimento do Título",
        help_text="Calculado automaticamente: data de admissão + validade do título."
    )
    situacao = models.CharField(max_length=10, choices=Situacao.choices, default=Situacao.ATIVO)
    foto = models.ImageField(upload_to='fotos_socios/', blank=True, null=True)
    observacoes = models.TextField(blank=True, verbose_name="Observações")

    def save(self, *args, **kwargs):
        # O vencimento do título é sempre recalculado a partir da admissão + validade
        self.vencimento_titulo = calcular_vencimento_titulo(self.data_admissao, self.validade_titulo)
        super().save(*args, **kwargs)

    def __str__(self):
        m = self.matricula or self.num_registro
        return f"{self.nome} (Matrícula: {m})"

    class Meta:
        verbose_name = "Sócio"
        verbose_name_plural = "Sócios"
        ordering = ['nome']
        # Registro, Matrícula e contrato únicos POR EMPRESA
        unique_together = (
            ('empresa', 'num_registro'),
            ('empresa', 'matricula'),
        )

# Modelo de Dependente
class Dependente(models.Model):
    socio_titular = models.ForeignKey(Socio, on_delete=models.CASCADE, related_name='dependentes')
    nome = models.CharField(max_length=255, verbose_name="Nome Completo")
    data_nascimento = models.DateField(
        blank=True, 
        null=True,
        verbose_name="Data de Nascimento"
    )
    cpf = models.CharField(max_length=14, unique=True, blank=True, null=True, verbose_name="CPF")
    class TipoParentesco(models.TextChoices):
        CONJUGE = 'CONJUGE', 'Cônjuge'
        FILHO = 'FILHO', 'Filho(a)'
        PAI = 'PAI', 'Pai'
        MAE = 'MAE', 'Mãe'
        OUTRO = 'OUTRO', 'Outro'
    parentesco = models.CharField(
        max_length=10, 
        choices=TipoParentesco.choices, 
        verbose_name="Parentesco"
    )
    foto = models.ImageField(upload_to='fotos_dependentes/', blank=True, null=True)
    
    def __str__(self):
        return f"{self.nome} (Dependente de {self.socio_titular.nome})"
    class Meta:
        verbose_name = "Dependente"
        verbose_name_plural = "Dependentes"
        ordering = ['nome']

class ConfiguracaoSistema(models.Model):
    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE)
    chave = models.CharField(max_length=50, verbose_name="Chave de Configuração")
    valor = models.CharField(max_length=255, verbose_name="Valor da Configuração")
    descricao = models.TextField(blank=True)

    def __str__(self):
        return f"{self.chave} ({self.empresa.nome})"

    class Meta:
        verbose_name = "Parâmetro do Sistema"
        verbose_name_plural = "Parâmetros do Sistema"
        unique_together = ('empresa', 'chave')


# ==============================================================================
# MODELOS AVANÇADOS (DESATIVADOS TEMPORARIAMENTE)
# Vamos reativá-los no futuro, quando precisarmos deles.
# ==============================================================================
#
# Usuario = get_user_model()
#
#
# class Auditoria(models.Model):
#     # ... (código do modelo)
#
# class Backup(models.Model):
#     # ... (código do modelo)
#
# class Notificacao(models.Model):
#     # ... (código do modelo)
#