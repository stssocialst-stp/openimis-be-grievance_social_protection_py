"""Roteiro do MRR: registo (anónimo / verificado / não verificado), admissão, rejeição, resolução e filas."""
import datetime
import json

from graphene import Schema
from graphene.test import Client
from graphql_relay import to_global_id

from core.models import MutationLog, Role
from core.models.openimis_graphql_test_case import openIMISGraphQLTestCase, BaseTestContext
from core.test_helpers import create_test_interactive_user
from location.models import Location

from grievance_social_protection.models import Ticket, TicketPriority, TicketInvolvedParty, TicketCategory
from grievance_social_protection.schema import Query, Mutation

ROLE_REGISTRAR = 'Registador de Reclamações'
ROLE_ADMISSION = 'Especialista em Admissão de Reclamações'
ROLE_RESOLUTION = 'Responsável pela Resolução – Área Funcional'


def error_text(log):
    """MutationLog.error guarda JSON com caracteres escapados: devolve o texto legível."""
    return json.dumps(json.loads(log.error), ensure_ascii=False) if log.error else ''


def role_id(name):
    return Role.objects.get(name=name, validity_to__isnull=True).id


class MrrRoteiroTestCase(openIMISGraphQLTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.registrar = create_test_interactive_user(username='mrr_registrar', roles=[role_id(ROLE_REGISTRAR)])
        cls.admission = create_test_interactive_user(username='mrr_admission', roles=[role_id(ROLE_ADMISSION)])
        cls.resolver = create_test_interactive_user(username='mrr_resolver', roles=[role_id(ROLE_RESOLUTION)])
        # outra área funcional: tem direito de resolver, mas não é a área atribuída
        cls.other_area = Role.objects.create(name='MRR teste outra área', is_system=0, is_blocked=False,
                                             audit_user_id=-1)
        from core.models import RoleRight
        for right in (127000, 127004, 127005, 127006):
            RoleRight.objects.create(role=cls.other_area, right_id=right, audit_user_id=-1)
        cls.other_resolver = create_test_interactive_user(username='mrr_other', roles=[cls.other_area.id])

        region = Location.objects.create(code='MRRR', name='Região MRR', type='R', audit_user_id=-1)
        cls.district = Location.objects.create(code='MRRD', name='Distrito MRR', type='D', parent=region,
                                               audit_user_id=-1)
        cls.high = TicketPriority.objects.get(codigo='ALTA', validity_to__isnull=True)
        cls.low = TicketPriority.objects.get(codigo='BAIXA', validity_to__isnull=True)
        cls.parties = list(TicketInvolvedParty.objects.filter(validity_to__isnull=True)[:2])
        cls.subcategory = TicketCategory.objects.filter(parent__isnull=False, validity_to__isnull=True).first()

        cls.gql = Client(Schema(query=Query, mutation=Mutation))

    # --- helpers -----------------------------------------------------------------

    def run_mutation(self, user, mutation, fields, mutation_id):
        body = ', '.join(f'{key}: {value}' for key, value in fields.items())
        payload = f'mutation {{ {mutation}(input: {{ {body}, clientMutationId: "{mutation_id}" }}) ' \
                  f'{{ clientMutationId }} }}'
        result = self.gql.execute(payload, context=BaseTestContext(user).get_request())
        self.assertNotIn('errors', result, result)
        return MutationLog.objects.get(client_mutation_id=mutation_id)

    def create_ticket(self, title, **fields):
        fields = {'title': f'"{title}"', **fields}
        log = self.run_mutation(self.registrar, 'createTicket', fields, f'create-{title}')
        self.assertFalse(log.error, log.error)
        return Ticket.objects.get(title=title)

    def admit(self, ticket, priority, area_id, mutation_id, involves_children=None):
        fields = {
            'id': f'"{ticket.id}"',
            'priorityId': f'"{to_global_id("TicketPriorityGQLType", priority.id)}"',
            'functionalAreaId': f'"{area_id}"',
        }
        if involves_children is not None:
            fields['involvesChildren'] = 'true' if involves_children else 'false'
        return self.run_mutation(self.admission, 'admitTicket', fields, mutation_id)

    def resolve(self, user, ticket, mutation_id):
        ids = ', '.join(f'"{to_global_id("TicketInvolvedPartyGQLType", p.id)}"' for p in self.parties)
        fields = {'id': f'"{ticket.id}"', 'agreements': '"Pagamento regularizado"', 'involvedPartyIds': f'[{ids}]'}
        return self.run_mutation(user, 'resolveTicket', fields, mutation_id)

    def queue_titles(self, user):
        result = self.gql.execute('{ tickets(myQueue: true) { edges { node { title } } } }',
                                     context=BaseTestContext(user).get_request())
        self.assertNotIn('errors', result, result)
        return {edge['node']['title'] for edge in result['data']['tickets']['edges']}

    # --- registo -----------------------------------------------------------------

    def test_create_anonymous(self):
        ticket = self.create_ticket('mrr anonima', isAnonymous='true')
        self.assertTrue(ticket.is_anonymous)
        self.assertEqual(ticket.status, Ticket.TicketStatus.RECEIVED)

    def test_create_anonymous_with_reporter_data_fails(self):
        log = self.run_mutation(self.registrar, 'createTicket',
                                {'title': '"mrr anon com nome"', 'isAnonymous': 'true', 'reporterName': '"Ana"'},
                                'create-anon-nome')
        self.assertTrue(log.error)
        self.assertIn('anónima', error_text(log))

    def test_create_unverified_missing_fields_fails(self):
        log = self.run_mutation(self.registrar, 'createTicket',
                                {'title': '"mrr incompleto"', 'reporterName': '"Ana"'}, 'create-incompleto')
        self.assertTrue(log.error)
        self.assertIn('data de nascimento', error_text(log))
        self.assertFalse(Ticket.objects.filter(title='mrr incompleto').exists())

    def test_create_without_title_fails(self):
        log = self.run_mutation(self.registrar, 'createTicket', {'isAnonymous': 'true'}, 'create-sem-titulo')
        self.assertTrue(log.error)
        self.assertIn('título', error_text(log))

    def test_create_unverified(self):
        ticket = self.create_ticket(
            'mrr nao verificado', reporterName='"Ana Costa"', reporterDob='"1990-05-01"', reporterGender='"F"',
            reporterDistrictId=f'"{self.district.id}"', reporterLocality='"Neves"', reporterPhone='"9900000"',
            categoryId=f'"{to_global_id("TicketCategoryGQLType", self.subcategory.id)}"',
        )
        self.assertEqual(ticket.reporter_name, 'Ana Costa')
        self.assertEqual(ticket.reporter_district_id, self.district.id)
        self.assertEqual(ticket.category_id, self.subcategory.id)
        self.assertIsNotNone(ticket.category.parent_id)

    def test_create_verified_returns_nia(self):
        from individual.models import Individual, Group, GroupIndividual
        person = Individual(first_name='Beneficiario', last_name='Teste', dob='1985-01-01')
        person.save(username=self.registrar.username)
        group = Group(code='MRRNIA1')
        group.save(username=self.registrar.username)
        GroupIndividual(group=group, individual=person).save(username=self.registrar.username)

        ticket = self.create_ticket('mrr verificado', reporterType='"Individual"', reporterId=f'"{person.id}"')
        result = self.gql.execute(
            '{ tickets(title: "mrr verificado") { edges { node { reporterNia reporterFirstName } } } }',
            context=BaseTestContext(self.registrar).get_request())
        node = result['data']['tickets']['edges'][0]['node']
        self.assertEqual(node['reporterNia'], 'MRRNIA1')
        self.assertEqual(node['reporterFirstName'], 'Beneficiario')
        self.assertFalse(ticket.is_anonymous)

    # --- admissão / rejeição -----------------------------------------------------

    def test_admit_children_requires_high_priority(self):
        ticket = self.create_ticket('mrr criancas', isAnonymous='true')
        log = self.admit(ticket, self.low, role_id(ROLE_RESOLUTION), 'admit-criancas-baixa', involves_children=True)
        self.assertTrue(log.error)
        self.assertIn('crianças', error_text(log))
        log = self.admit(ticket, self.high, role_id(ROLE_RESOLUTION), 'admit-criancas-alta', involves_children=True)
        self.assertFalse(log.error, log.error)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.TicketStatus.OPEN)
        self.assertEqual(ticket.priority_id, self.high.id)
        self.assertEqual(ticket.functional_area_id, role_id(ROLE_RESOLUTION))
        self.assertIsNotNone(ticket.admission_date)

    def test_admit_requires_admission_right(self):
        ticket = self.create_ticket('mrr sem direito', isAnonymous='true')
        fields = {'id': f'"{ticket.id}"', 'priorityId': f'"{self.low.id}"',
                  'functionalAreaId': f'"{role_id(ROLE_RESOLUTION)}"'}
        log = self.run_mutation(self.registrar, 'admitTicket', fields, 'admit-sem-direito')
        self.assertTrue(log.error)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.TicketStatus.RECEIVED)

    def test_reject_requires_reason(self):
        ticket = self.create_ticket('mrr rejeitar', isAnonymous='true')
        log = self.run_mutation(self.admission, 'rejectTicket',
                                {'id': f'"{ticket.id}"', 'rejectionReason': '"  "'}, 'reject-vazio')
        self.assertTrue(log.error)
        log = self.run_mutation(self.admission, 'rejectTicket',
                                {'id': f'"{ticket.id}"', 'rejectionReason': '"Fora do âmbito"'}, 'reject-ok')
        self.assertFalse(log.error, log.error)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.TicketStatus.REJECTED)
        self.assertEqual(ticket.rejection_reason, 'Fora do âmbito')

    # --- resolução e filas ---------------------------------------------------------

    def test_resolution_only_by_functional_area(self):
        ticket = self.create_ticket('mrr resolver', isAnonymous='true')
        self.assertFalse(self.admit(ticket, self.low, role_id(ROLE_RESOLUTION), 'admit-resolver').error)

        log = self.resolve(self.other_resolver, ticket, 'resolve-outra-area')
        self.assertTrue(log.error)
        self.assertIn('área funcional', error_text(log))

        log = self.resolve(self.resolver, ticket, 'resolve-area')
        self.assertFalse(log.error, log.error)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.TicketStatus.RESOLVED)
        self.assertEqual(ticket.resolution_agreements, 'Pagamento regularizado')
        self.assertEqual(ticket.resolution_date, datetime.date.today())
        self.assertEqual(set(ticket.involved_parties.values_list('id', flat=True)), {p.id for p in self.parties})

    def test_queues(self):
        received = self.create_ticket('mrr fila recebida', isAnonymous='true')
        admitted = self.create_ticket('mrr fila admitida', isAnonymous='true')
        self.assertFalse(self.admit(admitted, self.low, role_id(ROLE_RESOLUTION), 'admit-fila').error)

        admission_queue = self.queue_titles(self.admission)
        self.assertIn(received.title, admission_queue)
        self.assertNotIn(admitted.title, admission_queue)

        self.assertIn(admitted.title, self.queue_titles(self.resolver))
        self.assertNotIn(received.title, self.queue_titles(self.resolver))
        self.assertNotIn(admitted.title, self.queue_titles(self.other_resolver))

    def test_update_comment_by_functional_area(self):
        ticket = self.create_ticket('mrr comentario', isAnonymous='true')
        self.assertFalse(self.admit(ticket, self.low, role_id(ROLE_RESOLUTION), 'admit-comentario').error)
        result = self.gql.execute(
            f'mutation {{ createComment(input: {{ ticketId: "{ticket.id}", comment: "Contactado o banco", '
            f'clientMutationId: "comentario-area" }}) {{ clientMutationId }} }}',
            context=BaseTestContext(self.resolver).get_request())
        self.assertNotIn('errors', result, result)
        self.assertFalse(MutationLog.objects.get(client_mutation_id='comentario-area').error)
