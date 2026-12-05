# socios/urls.py
from django.urls import path
from .views import (
    SocioListView, SocioCreateView, SocioUpdateView, SocioDeleteView,
    GerarMensalidadeIndividualView, SocioPDFView, SocioListPDFView,
    SocioDebitosView, UltimoNumRegistroView,
    CategoriaSocioListView, CategoriaSocioCreateView,
    CategoriaSocioUpdateView, CategoriaSocioDeleteActionView,
    ConvenioListView, ConvenioCreateView,
    ConvenioUpdateView, ConvenioDeleteActionView
)

app_name = 'socios'

urlpatterns = [
    path('', SocioListView.as_view(), name='lista_socios'),
    path('adicionar/', SocioCreateView.as_view(), name='adicionar_socio'),
    path('<int:pk>/editar/', SocioUpdateView.as_view(), name='editar_socio'),
    path('<int:pk>/excluir/', SocioDeleteView.as_view(), name='excluir_socio'),
    path('<int:pk>/gerar-mensalidade/', GerarMensalidadeIndividualView.as_view(), name='gerar_mensalidade_individual'),
    path('ultimo-registro/', UltimoNumRegistroView.as_view(), name='ultimo_num_registro'),
    path('categorias/', CategoriaSocioListView.as_view(), name='lista_categorias'),
    path('categorias/adicionar/', CategoriaSocioCreateView.as_view(), name='adicionar_categoria'),
    path('categorias/<int:pk>/editar/', CategoriaSocioUpdateView.as_view(), name='editar_categoria'),
    path('categorias/<int:pk>/delete-action/', CategoriaSocioDeleteActionView.as_view(), name='excluir_categoria_action'),
    path('convenios/', ConvenioListView.as_view(), name='lista_convenios'),
    path('convenios/adicionar/', ConvenioCreateView.as_view(), name='adicionar_convenio'),
    path('convenios/<int:pk>/editar/', ConvenioUpdateView.as_view(), name='editar_categoria'),
    path('convenios/<int:pk>/delete-action/', ConvenioDeleteActionView.as_view(), name='excluir_convenio_action'),
    path('relatorio/pdf/', SocioListPDFView.as_view(), name='relatorio_pdf'),
    path('<int:pk>/debitos/', SocioDebitosView.as_view(), name='socio_debitos'),
    path('<int:pk>/pdf/', SocioPDFView.as_view(), name='socio_pdf'),
]