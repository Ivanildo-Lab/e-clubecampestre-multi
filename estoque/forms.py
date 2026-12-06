from django import forms
from django_select2.forms import ModelSelect2Widget
from .models import Produto, CategoriaProduto, MovimentacaoEstoque, NotaFiscalCompra, NotaFiscalItem
from fornecedores.models import Fornecedor
from financeiro.models import Caixa, PlanoDeContas


class CategoriaProdutoForm(forms.ModelForm):
    class Meta:
        model = CategoriaProduto
        fields = ['nome', 'descricao']
        widgets = {
            'nome': forms.TextInput(attrs={'placeholder': 'Ex: Bebidas, Alimentos, Material de Limpeza...'}),
            'descricao': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Descricao opcional da categoria...'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            field.widget.attrs['class'] = 'form-control'


class ProdutoForm(forms.ModelForm):
    class Meta:
        model = Produto
        fields = [
            'nome', 'descricao', 'codigo_barras', 'categoria', 'unidade',
            'preco_custo', 'preco_venda', 'estoque_atual', 'estoque_minimo',
            'imagem', 'exibir_cardapio', 'controla_estoque', 'ativo'
        ]
        widgets = {
            'nome': forms.TextInput(attrs={'placeholder': 'Nome do produto'}),
            'descricao': forms.Textarea(attrs={'rows': 3}),
            'codigo_barras': forms.TextInput(attrs={'placeholder': 'Codigo de barras (opcional)'}),
            'preco_custo': forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
            'preco_venda': forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
            'estoque_atual': forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
            'estoque_minimo': forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
        }

    def __init__(self, *args, **kwargs):
        empresa = kwargs.pop('empresa', None)
        super().__init__(*args, **kwargs)
        if empresa:
            self.fields['categoria'].queryset = CategoriaProduto.objects.filter(empresa=empresa)
        for field_name, field in self.fields.items():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs['class'] = 'form-control'

    def clean_codigo_barras(self):
        codigo = self.cleaned_data.get('codigo_barras')
        if codigo:
            codigo = codigo.strip()
        return codigo if codigo else None


class MovimentacaoEstoqueForm(forms.ModelForm):
    class Meta:
        model = MovimentacaoEstoque
        fields = ['produto', 'tipo', 'quantidade', 'fornecedor', 'valor_compra', 'motivo', 'observacao']
        widgets = {
            'motivo': forms.TextInput(attrs={'placeholder': 'Ex: Compra, Venda, Ajuste de inventario...'}),
            'observacao': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Observacao opcional...'}),
            'quantidade': forms.NumberInput(attrs={'step': '0.01', 'min': '0.01'}),
            'valor_compra': forms.NumberInput(attrs={'step': '0.01', 'min': '0', 'placeholder': '0.00'}),
        }

    def __init__(self, *args, **kwargs):
        empresa = kwargs.pop('empresa', None)
        super().__init__(*args, **kwargs)
        if empresa:
            self.fields['produto'].queryset = Produto.objects.filter(empresa=empresa, ativo=True)
            self.fields['fornecedor'].queryset = Fornecedor.objects.filter(empresa=empresa)
        self.fields['fornecedor'].required = False
        self.fields['valor_compra'].required = False
        for field_name, field in self.fields.items():
            field.widget.attrs['class'] = 'form-control'

    def clean(self):
        cleaned_data = super().clean()
        tipo = cleaned_data.get('tipo')
        quantidade = cleaned_data.get('quantidade')
        produto = cleaned_data.get('produto')
        valor_compra = cleaned_data.get('valor_compra')

        if tipo and quantidade and produto:
            if tipo == 'SAIDA' and produto.controla_estoque and quantidade > produto.estoque_atual:
                raise forms.ValidationError(
                    f'Estoque insuficiente. Disponivel: {produto.estoque_atual} {produto.get_unidade_display()}'
                )
            if tipo == 'AJUSTE' and quantidade < 0:
                raise forms.ValidationError('Para ajuste, use a quantidade atual do estoque no campo quantidade.')
            if tipo == 'ENTRADA' and (not valor_compra or valor_compra <= 0):
                raise forms.ValidationError('Para entradas, o valor total da compra e obrigatorio.')
        return cleaned_data


# ============================================================
# FORMULÁRIOS DE NOTA FISCAL DE COMPRA
# ============================================================

class NotaFiscalCompraForm(forms.ModelForm):
    """Formulário do cabeçalho da nota fiscal de compra."""
    fornecedor = forms.ModelChoiceField(
        queryset=Fornecedor.objects.all(),
        label="Fornecedor",
        widget=ModelSelect2Widget(
            model=Fornecedor,
            search_fields=['nome__icontains', 'nome_fantasia__icontains', 'cpf_cnpj__icontains'],
            attrs={
                'data-placeholder': 'Digite para buscar o fornecedor...',
                'data-width': '100%',
            }
        )
    )

    class Meta:
        model = NotaFiscalCompra
        fields = [
            'fornecedor', 'numero_nf', 'serie', 'chave_acesso',
            'data_emissao', 'data_entrada', 'natureza_operacao',
            'valor_frete', 'valor_desconto', 'observacao',
        ]
        widgets = {
            'data_emissao': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
            'data_entrada': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
            'numero_nf': forms.TextInput(attrs={'placeholder': 'Ex: 000.295.421'}),
            'serie': forms.TextInput(attrs={'placeholder': 'Ex: 001'}),
            'chave_acesso': forms.TextInput(attrs={'placeholder': 'Chave de acesso (44 dígitos) - opcional'}),
            'natureza_operacao': forms.TextInput(attrs={'placeholder': 'Ex: VENDA C/ SUBST. TRIBUTARIA'}),
            'valor_frete': forms.NumberInput(attrs={'step': '0.01', 'min': '0', 'placeholder': '0.00'}),
            'valor_desconto': forms.NumberInput(attrs={'step': '0.01', 'min': '0', 'placeholder': '0.00'}),
            'observacao': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Observação opcional...'}),
        }

    def __init__(self, *args, **kwargs):
        empresa = kwargs.pop('empresa', None)
        super().__init__(*args, **kwargs)
        if empresa:
            self.fields['fornecedor'].queryset = Fornecedor.objects.filter(empresa=empresa)
        self.fields['fornecedor'].empty_label = "Selecione o fornecedor..."
        for field_name, field in self.fields.items():
            # Não sobrescreve o widget select2
            if not isinstance(field.widget, ModelSelect2Widget):
                field.widget.attrs['class'] = 'form-control'


class NotaFiscalItemForm(forms.Form):
    """Formulário de um item (produto) da nota fiscal — não é ModelForm."""
    produto = forms.ModelChoiceField(
        queryset=Produto.objects.all(), label="Produto",
        empty_label="Selecione...",
        widget=ModelSelect2Widget(
            model=Produto,
            search_fields=['nome__icontains', 'codigo_barras__icontains'],
            attrs={
                'data-placeholder': 'Buscar produto...',
                'data-width': '100%',
            }
        )
    )
    quantidade = forms.DecimalField(
        max_digits=10, decimal_places=2, label="Qtd.",
        min_value=0.01,
        widget=forms.NumberInput(attrs={'step': '0.01', 'min': '0.01', 'placeholder': '0'})
    )
    valor_unitario = forms.DecimalField(
        max_digits=12, decimal_places=4, label="V. Unitário (R$)",
        min_value=0,
        widget=forms.NumberInput(attrs={'step': '0.0001', 'min': '0', 'placeholder': '0.0000'})
    )

    def __init__(self, *args, **kwargs):
        empresa = kwargs.pop('empresa', None)
        super().__init__(*args, **kwargs)
        if empresa:
            self.fields['produto'].queryset = Produto.objects.filter(
                empresa=empresa, ativo=True, controla_estoque=True
            ).order_by('nome')
        for field_name, field in self.fields.items():
            # Não sobrescreve o widget select2
            if not isinstance(field.widget, ModelSelect2Widget):
                field.widget.attrs['class'] = 'form-control'


NotaFiscalItemFormSet = forms.formset_factory(
    NotaFiscalItemForm, extra=3, can_delete=True
)


class DuplicataForm(forms.Form):
    """Uma duplicata (parcela) da nota fiscal."""
    vencimento = forms.DateField(
        label="Vencimento",
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})
    )
    valor = forms.DecimalField(
        max_digits=10, decimal_places=2, label="Valor (R$)",
        min_value=0.01,
        widget=forms.NumberInput(attrs={'step': '0.01', 'min': '0.01', 'placeholder': '0.00'})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            field.widget.attrs['class'] = 'form-control'


DuplicataFormSet = forms.formset_factory(DuplicataForm, extra=3, can_delete=True)


class NotaFiscalFinanceiroForm(forms.Form):
    """Formulário da seção financeira: escolhe entre duplicatas ou pagamento à vista."""
    FORMA_CHOICES = [
        ('DUPLICATAS', 'Parcelar nas Duplicatas'),
        ('VISTA', 'Pagamento à Vista (Caixa)'),
    ]
    forma_pagamento = forms.ChoiceField(
        choices=FORMA_CHOICES, label="Forma de Pagamento",
        widget=forms.RadioSelect, initial='DUPLICATAS'
    )
    plano_de_contas = forms.ModelChoiceField(
        queryset=PlanoDeContas.objects.all(), label="Plano de Contas (Despesa)",
        empty_label="Selecione..."
    )
    caixa = forms.ModelChoiceField(
        queryset=Caixa.objects.all(), label="Caixa / Conta",
        required=False, empty_label="Selecione o caixa..."
    )
    data_lancamento = forms.DateField(
        label="Data do Lançamento", required=False,
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})
    )

    def __init__(self, *args, **kwargs):
        empresa = kwargs.pop('empresa', None)
        super().__init__(*args, **kwargs)
        if empresa:
            self.fields['plano_de_contas'].queryset = PlanoDeContas.objects.filter(
                empresa=empresa, tipo='DESPESA', aceita_lancamentos=True
            ).order_by('codigo')
            self.fields['caixa'].queryset = Caixa.objects.filter(empresa=empresa)
        for field_name, field in self.fields.items():
            if not isinstance(field.widget, forms.RadioSelect):
                field.widget.attrs['class'] = 'form-control'

    def clean(self):
        cleaned = super().clean()
        forma = cleaned.get('forma_pagamento')
        if forma == 'DUPLICATAS':
            if not cleaned.get('plano_de_contas'):
                self.add_error('plano_de_contas', 'Selecione o plano de contas.')
        elif forma == 'VISTA':
            if not cleaned.get('caixa'):
                self.add_error('caixa', 'Selecione o caixa para lançar a saída.')
            if not cleaned.get('data_lancamento'):
                self.add_error('data_lancamento', 'Informe a data do lançamento.')
            if not cleaned.get('plano_de_contas'):
                self.add_error('plano_de_contas', 'Selecione o plano de contas.')
        return cleaned
