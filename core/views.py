# core/views.py

import json
from django.views.generic import TemplateView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Sum
from django.utils import timezone
from django.db.models.functions import TruncMonth
from django.urls import reverse_lazy
from django.http import FileResponse, Http404
from django.conf import settings
import os

from .models import Empresa, Socio, Dependente
from financeiro.models import Mensalidade
from .help_data import PARAMETROS_SISTEMA # Importa nossa lista de ajuda


def serve_media(request, path):
    """
    Serve arquivos de mídia em produção (DEBUG=False).
    Necessário porque o Django não serve mídia em produção e o Traefik/Coolify
    não está configurado para servir /media/ do volume persistente.
    """
    # Segurança: apenas arquivos dentro de MEDIA_ROOT
    file_path = os.path.join(settings.MEDIA_ROOT, path)
    file_path = os.path.normpath(file_path)
    
    if not file_path.startswith(os.path.normpath(settings.MEDIA_ROOT)):
        raise Http404("Acesso negado")
    
    if not os.path.exists(file_path):
        raise Http404("Arquivo não encontrado")
    
    return FileResponse(open(file_path, 'rb'))


class HomeView(LoginRequiredMixin, TemplateView):
    template_name = 'index.html'
    login_url = reverse_lazy('usuarios:site-login')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['titulo_pagina'] = 'Dashboard'
        
        # A MUDANÇA MAIS IMPORTANTE: Pega a empresa do usuário logado
        empresa_atual = self.request.user.empresa
        
        # Se por algum motivo o usuário não tiver empresa (ex: superuser), não quebra
        if not empresa_atual:
            return context

        Mensalidade.objects.atualizar_status_atrasadas()
        hoje = timezone.now()

        # --- DADOS PARA OS CARDS (AGORA FILTRADOS PELA EMPRESA) ---
        socios_da_empresa = Socio.objects.filter(empresa=empresa_atual)
        mensalidades_da_empresa = Mensalidade.objects.filter(socio__empresa=empresa_atual)

        context['total_socios'] = socios_da_empresa.filter(situacao='ATIVO').count()
        
        mensalidades_mes_corrente = mensalidades_da_empresa.filter(competencia__month=hoje.month, competencia__year=hoje.year)
        context['receita_mensal'] = mensalidades_mes_corrente.filter(status='PAGA').aggregate(total=Sum('valor'))['total'] or 0
        
        pendentes_e_atrasadas = mensalidades_da_empresa.filter(status__in=['PENDENTE', 'ATRASADA'])
        context['pagamentos_pendentes'] = pendentes_e_atrasadas.count()

        total_cobradas_geral = mensalidades_da_empresa.count()
        if total_cobradas_geral > 0:
            taxa_inadimplencia = (pendentes_e_atrasadas.filter(status='ATRASADA').count() / total_cobradas_geral) * 100
        else:
            taxa_inadimplencia = 0
        context['taxa_inadimplencia'] = round(taxa_inadimplencia, 2)

        # --- DADOS PARA O GRÁFICO (AGORA FILTRADOS PELA EMPRESA) ---
        seis_meses_atras = hoje - timezone.timedelta(days=180)
        receitas_por_mes = mensalidades_da_empresa.filter(
            status='PAGA',
            data_pagamento__gte=seis_meses_atras
        ).annotate(
            mes=TruncMonth('data_pagamento')
        ).values('mes').annotate(
            total=Sum('valor')
        ).order_by('mes')

        chart_labels = [mes['mes'].strftime('%b/%Y') for mes in receitas_por_mes]
        chart_data = [float(mes['total']) for mes in receitas_por_mes]
        context['chart_labels_json'] = json.dumps(chart_labels)
        context['chart_data_json'] = json.dumps(chart_data)

        # --- DADOS PARA ATIVIDADE RECENTE (AGORA FILTRADOS PELA EMPRESA) ---
        context['atividades_recentes'] = mensalidades_da_empresa.filter(status='PAGA').order_by('-data_pagamento')[:5]

        # --- DADOS PARA LISTA DE INADIMPLENTES (AGORA FILTRADOS PELA EMPRESA) ---
        context['inadimplentes'] = pendentes_e_atrasadas.filter(
            status='ATRASADA'
        ).select_related('socio').order_by('data_vencimento')[:10]
        
        return context

class LandingPageView(TemplateView):
    template_name = 'landing_page.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        empresa_para_exibir = None
        
        # A única lógica: se o usuário estiver logado e tiver uma empresa,
        # nós a definimos. Caso contrário, a variável permanece 'None'.
        if self.request.user.is_authenticated and hasattr(self.request.user, 'empresa'):
            empresa_para_exibir = self.request.user.empresa
            
        context['empresa_logada'] = empresa_para_exibir
        return context

# No final de core/views.py
from .help_data import PARAMETROS_SISTEMA # Importa nossa lista de ajuda

class HelpView(LoginRequiredMixin, TemplateView):
    template_name = 'core/ajuda.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['titulo_pagina'] = 'Ajuda e Parâmetros do Sistema'
        context['parametros'] = PARAMETROS_SISTEMA
        return context

# Adicione estes imports no topo
from django.views.generic import ListView, UpdateView
from .forms import ConfiguracaoSistemaForm
from .models import ConfiguracaoSistema

# =====================================================================
# TELEGRAM WEBHOOK — vincula cliente via comando /start
# =====================================================================
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST


@csrf_exempt
@require_POST
def telegram_webhook(request):
    """Recebe updates do Telegram Bot.
    Quando o cliente envia /start, vincula o chat_id ao cliente.
    """
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"ok": False}, status=400)

    message = data.get("message", {})
    chat_id = str(message.get("chat", {}).get("id", ""))
    text = (message.get("text", "") or "").strip()
    first_name = message.get("from", {}).get("first_name", "")
    username = message.get("from", {}).get("username", "")

    if not chat_id:
        return JsonResponse({"ok": True})

    # Comando /start — vincula chat_id ao cliente
    if text.lower().startswith("/start"):
        from cadastros.models import ClienteTelegram, Cliente

        # Extrai código do cliente se fornecido: /start C7414
        codigo = text.split(None, 1)[1].strip().upper() if len(text.split(None, 1)) > 1 else ""

        if codigo and codigo.startswith("C") and codigo[1:].isdigit():
            try:
                cliente = Cliente.objects.get(pk=int(codigo[1:]))
                obj, created = ClienteTelegram.objects.update_or_create(
                    chat_id=chat_id,
                    defaults={
                        "cliente": cliente,
                        "primeiro_nome": first_name,
                        "ativo": True,
                    }
                )
                # Envia confirmação
                import requests as req
                bot_token = getattr(settings, 'TELEGRAM_BOT_TOKEN', None)
                if bot_token:
                    confirm = (
                        f"✅ <b>Vinculado com sucesso!</b>\n\n"
                        f"Cliente: <b>{cliente.nome}</b>\n"
                        f"A partir de agora você receberá as cobranças por aqui."
                    )
                    req.post(
                        f"https://api.telegram.org/bot{bot_token}/sendMessage",
                        json={"chat_id": chat_id, "text": confirm, "parse_mode": "HTML"},
                        timeout=10,
                    )
                return JsonResponse({"ok": True, "vinculado": True})
            except Cliente.DoesNotExist:
                import requests as req
                bot_token = getattr(settings, 'TELEGRAM_BOT_TOKEN', None)
                if bot_token:
                    req.post(
                        f"https://api.telegram.org/bot{bot_token}/sendMessage",
                        json={
                            "chat_id": chat_id,
                            "text": "❌ Cliente não encontrado. Envie o código correto.",
                        },
                        timeout=10,
                    )
                return JsonResponse({"ok": True, "vinculado": False})
        else:
            # Sem código — pede para informar
            import requests as req
            bot_token = getattr(settings, 'TELEGRAM_BOT_TOKEN', None)
            if bot_token:
                req.post(
                    f"https://api.telegram.org/bot{bot_token}/sendMessage",
                    json={
                        "chat_id": chat_id,
                        "text": (
                            "Olá! 👋\n\n"
                            "Para receber suas cobranças por aqui, "
                            "envie o comando com seu código de cliente:\n\n"
                            "<code>/start C7414</code>\n\n"
                            "(substitua <code>C7414</code> pelo seu código)"
                        ),
                        "parse_mode": "HTML",
                    },
                    timeout=10,
                )
            return JsonResponse({"ok": True, "vinculado": False})

    # Qualquer outra mensagem — responde com instrução
    return JsonResponse({"ok": True})

# ... (suas outras views: HomeView, LandingPageView, HelpView) ...

class ConfiguracaoListView(LoginRequiredMixin, ListView):
    model = ConfiguracaoSistema
    template_name = 'core/configuracao_list.html'
    context_object_name = 'configuracoes'

    def get_queryset(self):
        empresa_atual = self.request.user.empresa
        
        # --- AUTO-INICIALIZAÇÃO DE PARÂMETROS ---
        # Lista de chaves obrigatórias que o sistema precisa
        chaves_padrao = [
            ('CAIXA_PADRAO_ID', 'ID do Caixa Padrão (Numérico)'),
            ('TAXA_JUROS_MENSAL', 'Taxa de Juros Mensal (%)'),
            ('PLANO_CONTAS_MENSALIDADE_ID', 'ID Plano de Contas (Receita Mensalidade)'),
            ('PLANO_CONTAS_JUROS_ID', 'ID Plano de Contas (Receita Juros)'),
        ]

        for chave, descricao_padrao in chaves_padrao:
            # Se não existe, cria com valor vazio
            obj, created = ConfiguracaoSistema.objects.get_or_create(
                empresa=empresa_atual,
                chave=chave,
                defaults={
                    'valor': '0',
                    'descricao': descricao_padrao
                }
            )
        
        return ConfiguracaoSistema.objects.filter(empresa=empresa_atual)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['titulo_pagina'] = 'Configurações do Sistema'
        return context

class ConfiguracaoUpdateView(LoginRequiredMixin, UpdateView):
    model = ConfiguracaoSistema
    form_class = ConfiguracaoSistemaForm
    template_name = 'core/configuracao_form.html'
    success_url = reverse_lazy('configuracoes_list')

    def get_queryset(self):
        return ConfiguracaoSistema.objects.filter(empresa=self.request.user.empresa)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['titulo_pagina'] = 'Editar Configuração'
        
        # --- A CORREÇÃO ESTÁ AQUI ---
        # Removido .get_chave_display(). Usamos .chave diretamente.
        context['titulo_cabecalho'] = f"Editando: {self.object.chave}"
        
        return context
    