from django.db import models
from django.utils import timezone
from core.models import Empresa


class CategoriaProduto(models.Model):
    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name='categorias_produto')
    nome = models.CharField(max_length=100, verbose_name="Nome")
    descricao = models.TextField(blank=True, verbose_name="Descricao")
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.nome

    class Meta:
        verbose_name = "Categoria de Produto"
        verbose_name_plural = "Categorias de Produtos"
        unique_together = ('empresa', 'nome')
        ordering = ['nome']


class Produto(models.Model):
    class UnidadeChoices(models.TextChoices):
        UN = 'UN', 'Unidade'
        KG = 'KG', 'Quilograma'
        L = 'L', 'Litro'
        M = 'M', 'Metro'
        CX = 'CX', 'Caixa'
        PC = 'PC', 'Peca'

    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name='produtos')
    categoria = models.ForeignKey(
        CategoriaProduto, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='produtos', verbose_name="Categoria"
    )
    nome = models.CharField(max_length=255, verbose_name="Nome do Produto")
    descricao = models.TextField(blank=True, verbose_name="Descricao")
    codigo_barras = models.CharField(max_length=50, blank=True, null=True, unique=True, verbose_name="Codigo de Barras")
    unidade = models.CharField(
        max_length=5, choices=UnidadeChoices.choices,
        default=UnidadeChoices.UN, verbose_name="Unidade de Medida"
    )
    preco_custo = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Preco de Custo (R$)")
    preco_venda = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Preco de Venda (R$)")
    estoque_atual = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Estoque Atual")
    estoque_minimo = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Estoque Minimo")
    ativo = models.BooleanField(default=True, verbose_name="Ativo")
    imagem = models.ImageField(upload_to='produtos/', blank=True, null=True, verbose_name="Foto do Produto")
    exibir_cardapio = models.BooleanField(default=True, verbose_name="Exibir no Cardápio")
    controla_estoque = models.BooleanField(
        default=True, verbose_name="Controla Estoque?",
        help_text="Desmarque para pratos, serviços e itens sem controle de estoque. Vendas não descontam nem bloqueiam por saldo."
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.nome} (Estoque: {self.estoque_atual} {self.get_unidade_display()})"

    @property
    def estoque_baixo(self):
        if not self.controla_estoque:
            return False
        return self.estoque_atual <= self.estoque_minimo

    class Meta:
        verbose_name = "Produto"
        verbose_name_plural = "Produtos"
        ordering = ['nome']


class MovimentacaoEstoque(models.Model):
    class TipoChoices(models.TextChoices):
        ENTRADA = 'ENTRADA', 'Entrada'
        SAIDA = 'SAIDA', 'Saida'
        AJUSTE = 'AJUSTE', 'Ajuste'

    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name='movimentacoes_estoque')
    produto = models.ForeignKey(Produto, on_delete=models.CASCADE, related_name='movimentacoes')
    tipo = models.CharField(max_length=10, choices=TipoChoices.choices, verbose_name="Tipo de Movimentacao")
    quantidade = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Quantidade")
    fornecedor = models.ForeignKey(
        'fornecedores.Fornecedor', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Fornecedor", related_name='movimentacoes_estoque'
    )
    valor_compra = models.DecimalField(
        max_digits=10, decimal_places=2, default=0,
        verbose_name="Valor Total da Compra (R$)"
    )
    motivo = models.CharField(max_length=255, verbose_name="Motivo")
    data_movimentacao = models.DateTimeField(default=timezone.now, verbose_name="Data da Movimentacao")
    usuario = models.ForeignKey(
        'usuarios.Usuario', on_delete=models.SET_NULL, null=True,
        verbose_name="Usuario Responsavel"
    )
    observacao = models.TextField(blank=True, verbose_name="Observacao")
    nota_fiscal = models.ForeignKey(
        'NotaFiscalCompra', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='movimentacoes', verbose_name="Nota Fiscal"
    )

    def __str__(self):
        return f"{self.tipo} - {self.produto.nome} ({self.quantidade})"

    class Meta:
        verbose_name = "Movimentacao de Estoque"
        verbose_name_plural = "Movimentacoes de Estoque"
        ordering = ['-data_movimentacao']


class NotaFiscalCompra(models.Model):
    """Cabeçalho de uma nota fiscal de compra (entrada de mercadoria)."""
    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name='notas_fiscais_compra')
    fornecedor = models.ForeignKey(
        'fornecedores.Fornecedor', on_delete=models.PROTECT,
        related_name='notas_fiscais', verbose_name="Fornecedor"
    )
    numero_nf = models.CharField(max_length=20, verbose_name="Número da NF")
    serie = models.CharField(max_length=5, blank=True, default='1', verbose_name="Série")
    chave_acesso = models.CharField(max_length=44, blank=True, verbose_name="Chave de Acesso")
    data_emissao = models.DateField(verbose_name="Data de Emissão")
    data_entrada = models.DateField(default=timezone.now, verbose_name="Data de Entrada")
    natureza_operacao = models.CharField(max_length=100, blank=True, verbose_name="Natureza da Operação")
    valor_total = models.DecimalField(
        max_digits=15, decimal_places=2, default=0, verbose_name="Valor Total da Nota (R$)"
    )
    valor_frete = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name="Frete (R$)"
    )
    valor_desconto = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name="Desconto (R$)"
    )
    observacao = models.TextField(blank=True, verbose_name="Observação")
    usuario = models.ForeignKey(
        'usuarios.Usuario', on_delete=models.SET_NULL, null=True, verbose_name="Usuário"
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"NF {self.numero_nf} - {self.fornecedor}"

    class Meta:
        verbose_name = "Nota Fiscal de Compra"
        verbose_name_plural = "Notas Fiscais de Compra"
        ordering = ['-data_entrada', '-numero_nf']
        unique_together = ('empresa', 'numero_nf')


class NotaFiscalItem(models.Model):
    """Item (produto) de uma nota fiscal de compra."""
    nota = models.ForeignKey(NotaFiscalCompra, on_delete=models.CASCADE, related_name='itens')
    produto = models.ForeignKey(
        Produto, on_delete=models.PROTECT, related_name='notas_fiscais_itens', verbose_name="Produto"
    )
    quantidade = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Quantidade")
    valor_unitario = models.DecimalField(
        max_digits=12, decimal_places=4, verbose_name="Valor Unitário (R$)"
    )
    valor_total = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name="Valor Total (R$)"
    )

    def save(self, *args, **kwargs):
        # Calcula o valor total automaticamente
        self.valor_total = (self.quantidade * self.valor_unitario).quantize(
            __import__('decimal').Decimal('0.01'),
            rounding=__import__('decimal').ROUND_HALF_UP
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.produto.nome} x{self.quantidade}"

    class Meta:
        verbose_name = "Item da Nota Fiscal"
        verbose_name_plural = "Itens da Nota Fiscal"
