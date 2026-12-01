# Roteiro do MRR: listas (categorias/subcategorias, canais, prioridades, envolvidos), direito de admissão
# e os 3 perfis do roteiro. Idempotente: compara pelo nome (sem maiúsculas/acentos) e só cria o que falta.
import unicodedata

from django.db import migrations
from django.utils import timezone

from core.utils import insert_role_right_for_system, remove_role_right_for_system

IMIS_ADMIN_ROLE_IS_SYSTEM = 64
ADMIT_TICKETS_RIGHT = 127007

# (código, nome, [subcategorias])
CATEGORIES = [
    ('AMBIENTAL', 'Ambiental', [
        'Produção de carvão',
        'Produção de álcool',
        'Contaminação de recursos hídricos e do ar',
        'Corte de árvores',
        'Outros - Ambiental',
    ]),
    ('SOCIAL', 'Social', [
        'Maus-tratos e abandono de menores',
        'Falha em matricular crianças na escola',
        'Uso indevido de fundos recebidos',
        'Não participação em atividades do PEP+',
        'Ausência de documento de identidade',
        'Outros - Social',
    ]),
    ('DESEMPENHO', 'Desempenho do Projeto', [
        'Erro de inclusão/exclusão',
        'Elegível, mas não recebendo benefícios do programa',
        'Conheço alguém que atende aos requisitos e recebe benefícios',
        'Conheço alguém que não atende aos requisitos e recebe benefícios',
        'Outros - Erro de inclusão/exclusão',
        'Falha de Registo',
    ]),
    ('PROVEDORES', 'Provedores de Serviço', [
        'Instalações inadequadas ou distantes',
        'Instalações fechadas',
        'Ausência de funcionários',
        'Má prestação de serviço',
        'Poucas ou nenhuma visita de técnicos',
        'Desejo por mais atividades de treinamento',
        'Retenção indevida do cartão de débito (Dbs24)',
        'Atraso na devolução do cartão de débito (Dbs24)',
        'PIN alterado/inválido',
        'Outros - Provedores de Serviço',
    ]),
    ('PAGAMENTO', 'Problemas de Pagamento', [
        'Recebimento de pagamento incorreto',
        'Pagamento atrasado',
        'Valor do pagamento é baixo',
        'Perda ou roubo do PIN/cartão Dobra24',
        'Expiração do cartão Dobra24',
        'Cartão Dobra24 bloqueado',
        'Ativação/desbloqueio',
        'Outros - Problemas de Pagamento',
    ]),
    ('CORRUPCAO', 'Corrupção e Ética', [
        'Solicitação de suborno para registar pessoas',
        'Desvio de fundos por técnicos/terceiros',
        'Outros - Corrupção e Ética',
    ]),
    ('OUTROS', 'Outros', []),
]

CHANNELS = [
    ('TELEFONE', 'Telefone'),
    ('EMAIL', 'Email'),
    ('FORMULARIO', 'Formulário/caixa'),
    ('PRESENCIAL_PF', 'Presencial (via ponto focal)'),
    ('PRESENCIAL_ESF', 'Presencial (via ESF)'),
]

# (código, nome, ordem) — o código ALTA é usado na regra "envolve crianças → prioridade Alta"
PRIORITIES = [
    ('BAIXA', 'Baixa', 1),
    ('MEDIA', 'Média', 2),
    ('ALTA', 'Alta', 3),
]

INVOLVED_PARTIES = [
    ('AFAP', 'AFAP'),
    ('UIP_DPSSF', 'UIP/DPSSF'),
    ('CAMARAS', 'Câmaras Distritais'),
    ('POLICIA_DISTRITAL', 'Polícia Distrital'),
    ('CACVD', 'CACVD'),
    ('CENTRO_SOCIAL', 'Centro Social Distrital'),
    ('PONTOS_FOCAIS', 'Pontos Focais'),
    ('POLICIA_JUDICIARIA', 'Polícia Judiciária'),
    ('OUTROS', 'Outros'),
]

ROLES = [
    ('Registador de Reclamações', [127000, 127001, 127004, 127005]),
    ('Especialista em Admissão de Reclamações', [127000, 127002, 127004, 127005, ADMIT_TICKETS_RIGHT]),
    ('Responsável pela Resolução – Área Funcional', [127000, 127004, 127005, 127006]),
]


def normalize(text):
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(text.lower().split())


def find_by_name(queryset, name):
    wanted = normalize(name)
    for obj in queryset:
        if normalize(obj.nome) == wanted:
            return obj
    return None


def get_or_create_lookup(model, codigo, nome, **extra):
    active = model.objects.filter(validity_to__isnull=True)
    existing = find_by_name(active, nome)
    if existing:
        return existing
    return model.objects.create(codigo=codigo, nome=nome, **extra)


def seed_categories(apps):
    TicketCategory = apps.get_model('grievance_social_protection', 'TicketCategory')
    for codigo, nome, subcategories in CATEGORIES:
        category = get_or_create_lookup(TicketCategory, codigo, nome)
        for number, sub_name in enumerate(subcategories, start=1):
            active = TicketCategory.objects.filter(validity_to__isnull=True)
            existing = find_by_name(active.filter(parent=category), sub_name) \
                or find_by_name(active.filter(parent__isnull=True), sub_name)
            if existing is None:
                TicketCategory.objects.create(codigo=f'{codigo}-{number:02}', nome=sub_name, parent=category)
            elif existing.parent_id is None and existing.id != category.id:
                # categoria criada antes como plana: passa a subcategoria
                existing.parent = category
                existing.save()


def seed_lookups(apps):
    TicketChannel = apps.get_model('grievance_social_protection', 'TicketChannel')
    TicketPriority = apps.get_model('grievance_social_protection', 'TicketPriority')
    TicketInvolvedParty = apps.get_model('grievance_social_protection', 'TicketInvolvedParty')
    for codigo, nome in CHANNELS:
        get_or_create_lookup(TicketChannel, codigo, nome)
    for codigo, nome, ordem in PRIORITIES:
        priority = get_or_create_lookup(TicketPriority, codigo, nome, ordem=ordem)
        if priority.codigo != codigo:
            # a regra das crianças procura a prioridade pelo código
            priority.codigo = codigo
            priority.save()
    for codigo, nome in INVOLVED_PARTIES:
        get_or_create_lookup(TicketInvolvedParty, codigo, nome)


def seed_roles(apps):
    Role = apps.get_model('core', 'Role')
    RoleRight = apps.get_model('core', 'RoleRight')
    now = timezone.now()
    for name, rights in ROLES:
        role = Role.objects.filter(name=name, validity_to__isnull=True).first()
        if role is None:
            role = Role.objects.create(
                name=name, is_system=0, is_blocked=False, audit_user_id=-1, validity_from=now,
            )
        for right_id in rights:
            if not RoleRight.objects.filter(role=role, right_id=right_id, validity_to__isnull=True).exists():
                RoleRight.objects.create(role=role, right_id=right_id, audit_user_id=-1, validity_from=now)


def seed(apps, schema_editor):
    seed_categories(apps)
    seed_lookups(apps)
    insert_role_right_for_system(IMIS_ADMIN_ROLE_IS_SYSTEM, ADMIT_TICKETS_RIGHT, apps)
    seed_roles(apps)


def unseed(apps, schema_editor):
    # As listas ficam (podem já estar em uso em reclamações); só se retiram os perfis e o direito novo.
    Role = apps.get_model('core', 'Role')
    RoleRight = apps.get_model('core', 'RoleRight')
    now = timezone.now()
    for role in Role.objects.filter(name__in=[name for name, _ in ROLES], validity_to__isnull=True):
        RoleRight.objects.filter(role=role, validity_to__isnull=True).update(validity_to=now)
        role.validity_to = now
        role.save()
    remove_role_right_for_system(IMIS_ADMIN_ROLE_IS_SYSTEM, ADMIT_TICKETS_RIGHT, apps)


class Migration(migrations.Migration):

    dependencies = [
        ('grievance_social_protection', '0022_mrr_roteiro'),
        ('core', '0031_alter_mutationlog_client_mutation_id'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
