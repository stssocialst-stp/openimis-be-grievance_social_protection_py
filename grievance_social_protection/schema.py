import graphene
from django.contrib.auth.models import AnonymousUser

from core.schema import OrderedDjangoFilterConnectionField
from core.schema import signal_mutation_module_validate
from django.db.models import Q
import graphene_django_optimizer as gql_optimizer
from graphene_django.filter import DjangoFilterConnectionField

from core.utils import append_validity_filter
from .apps import MODULE_NAME

from .gql_queries import *
from .gql_mutations import *
from django.utils.translation import gettext_lazy as _



def my_queue_filter(user):
    """
    Fila do roteiro: quem admite (direito 127007) vê as reclamações por admitir;
    os outros vêem as admitidas e por resolver cuja área funcional é um dos seus perfis.
    """
    from .services import user_role_ids
    queue = Q(status__in=[Ticket.TicketStatus.OPEN, Ticket.TicketStatus.IN_PROGRESS],
              functional_area_id__in=user_role_ids(user))
    if user.has_perms(TicketConfig.gql_mutation_admit_tickets_perms):
        queue |= Q(status=Ticket.TicketStatus.RECEIVED)
    return queue


class Query(graphene.ObjectType):
    tickets = OrderedDjangoFilterConnectionField(
        TicketGQLType,
        orderBy=graphene.List(of_type=graphene.String),
        show_history=graphene.Boolean(),
        client_mutation_id=graphene.String(),
        ticket_version=graphene.Int(),
        my_queue=graphene.Boolean(description="Fila do utilizador: a admitir (RECEIVED) ou a resolver pela sua área"),
        search=graphene.String(),
    )

    ticketsStr = OrderedDjangoFilterConnectionField(
        TicketGQLType,
        str=graphene.String(),
    )

    ticket_attachment_type = DjangoFilterConnectionField(
        TicketAttachmentTypeGQLType
    )

    ticket_attachments = DjangoFilterConnectionField(TicketAttachmentGQLType)

    ticket_details = OrderedDjangoFilterConnectionField(
        TicketGQLType,
        showHistory=graphene.Boolean(),
        orderBy=graphene.List(of_type=graphene.String),
    )

    grievance_config = graphene.Field(GrievanceTypeConfigurationGQLType)

    comments = OrderedDjangoFilterConnectionField(
        CommentGQLType,
        orderBy=graphene.List(of_type=graphene.String),
    )

    # Lookup table queries
    ticket_category = graphene.relay.Node.Field(TicketCategoryGQLType)
    ticket_categories = OrderedDjangoFilterConnectionField(
        TicketCategoryGQLType,
        orderBy=graphene.List(of_type=graphene.String),
    )

    ticket_channel = graphene.relay.Node.Field(TicketChannelGQLType)
    ticket_channels = OrderedDjangoFilterConnectionField(
        TicketChannelGQLType,
        orderBy=graphene.List(of_type=graphene.String),
    )

    ticket_flag = graphene.relay.Node.Field(TicketFlagGQLType)
    ticket_flags = OrderedDjangoFilterConnectionField(
        TicketFlagGQLType,
        orderBy=graphene.List(of_type=graphene.String),
    )

    ticket_involved_party = graphene.relay.Node.Field(TicketInvolvedPartyGQLType)
    ticket_involved_parties = OrderedDjangoFilterConnectionField(
        TicketInvolvedPartyGQLType,
        orderBy=graphene.List(of_type=graphene.String),
    )

    ticket_priority = graphene.relay.Node.Field(TicketPriorityGQLType)
    ticket_priorities = OrderedDjangoFilterConnectionField(
        TicketPriorityGQLType,
        orderBy=graphene.List(of_type=graphene.String),
    )

    def resolve_comments(self, info, **kwargs):
        user = info.context.user

        if not (user_associated_with_ticket(user) or user.has_perms(TicketConfig.gql_query_comments_perms)):
            raise PermissionDenied(_("Unauthorized"))

        return gql_optimizer.query(Comment.objects.all(), info)

    def resolve_ticket_details(self, info, **kwargs):
        if not info.context.user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))
        return gql_optimizer.query(
            Ticket.objects.filter(*append_validity_filter(**kwargs)).all().order_by('ticket_title', ), info
        )

    def resolve_tickets(self, info, **kwargs):
        """
        Extra steps to perform when Scheme is queried
        """
        # Check if user has permission
        if not info.context.user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))
        filters = []
        model = Ticket

        client_mutation_id = kwargs.get("client_mutation_id", None)
        if client_mutation_id:
            filters.append(Q(mutations__mutation__client_mutation_id=client_mutation_id))

        term = (kwargs.get("search") or "").strip()[:100]
        if term:
            filters.append(
                Q(code__icontains=term)
                | Q(key__icontains=term)
                | Q(title__icontains=term)
                | Q(description__icontains=term)
            )

        # Used to specify if user want to see all records including invalid records as history
        show_history = kwargs.get('show_history', False)
        ticket_version = kwargs.get('ticket_version', False)
        if kwargs.get('my_queue'):
            filters.append(my_queue_filter(info.context.user))
        if show_history or ticket_version:
            if ticket_version:
                filters.append(Q(version=ticket_version))
            query = model.history.filter(*filters).all().as_instances()
        else:
            query = model.objects.filter(*filters, is_deleted=False).all()

        return gql_optimizer.query(query, info)

    def resolve_ticketsStr(self, info, **kwargs):
        """
        Extra steps to perform when Scheme is queried
        """
        # Check if user has permission
        if not info.context.user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))
        filters = []

        # Used to specify if user want to see all records including invalid records as history
        show_history = kwargs.get('show_history', False)
        if not show_history:
            filters += append_validity_filter(**kwargs)

        client_mutation_id = kwargs.get("client_mutation_id", None)
        if client_mutation_id:
            filters.append(Q(mutations__mutation__client_mutation_id=client_mutation_id))

        term = (kwargs.get("search") or "").strip()[:100]
        if term:
            filters.append(
                Q(code__icontains=term)
                | Q(key__icontains=term)
                | Q(title__icontains=term)
                | Q(description__icontains=term)
            )

        term = (kwargs.get('str') or '').strip()[:100]
        if term:
            filters.append(Q(code__icontains=term) | Q(title__icontains=term) | Q(key__icontains=term))

        return gql_optimizer.query(Ticket.objects.filter(*filters).all(), info)

    def resolve_ticket_attachments(self, info, **kwargs):
        """
        Resolves ticket attachments for a specific ticket.
        """
        user = info.context.user

        # Check if the user has the required permissions
        if not user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))

        # Extract ticket ID from the arguments
        ticket_id = kwargs.get("ticket_id") or kwargs.get("ticket__id")
        if not ticket_id:
            raise ValueError(_("Ticket ID is required to fetch attachments."))

        # Query attachments for the specified ticket
        return gql_optimizer.query(
            TicketAttachment.objects.filter(ticket_id=ticket_id).all(),
            info
        )

    def resolve_grievance_config(self, info, **kwargs):
        user = info.context.user
        if type(user) is AnonymousUser:
            raise PermissionDenied(_("unauthorized"))
        if not info.context.user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))
        return GrievanceTypeConfigurationGQLType()

    def resolve_ticket_categories(self, info, **kwargs):
        if not info.context.user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))
        return TicketCategory.objects.filter(validity_to__isnull=True)

    def resolve_ticket_channels(self, info, **kwargs):
        if not info.context.user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))
        return TicketChannel.objects.filter(validity_to__isnull=True)

    def resolve_ticket_flags(self, info, **kwargs):
        if not info.context.user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))
        return TicketFlag.objects.filter(validity_to__isnull=True)

    def resolve_ticket_involved_parties(self, info, **kwargs):
        if not info.context.user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))
        return TicketInvolvedParty.objects.filter(validity_to__isnull=True)

    def resolve_ticket_priorities(self, info, **kwargs):
        if not info.context.user.has_perms(TicketConfig.gql_query_tickets_perms):
            raise PermissionDenied(_("unauthorized"))
        return TicketPriority.objects.filter(validity_to__isnull=True)


class Mutation(graphene.ObjectType):
    create_Ticket = CreateTicketMutation.Field()
    update_Ticket = UpdateTicketMutation.Field()
    delete_Ticket = DeleteTicketMutation.Field()

    create_comment = CreateCommentMutation.Field()

    resolve_grievance_by_comment = ResolveGrievanceByCommentMutation.Field()
    reopen_ticket = ReopenTicketMutation.Field()

    create_ticket_attachment = CreateTicketAttachmentMutation.Field()
    update_ticket_attachment = UpdateTicketAttachmentMutation.Field()
    delete_ticket_attachment = DeleteTicketAttachmentMutation.Field()

    # Lookup table CRUD mutations
    create_ticket_category = CreateTicketCategoryMutation.Field()
    update_ticket_category = UpdateTicketCategoryMutation.Field()
    delete_ticket_category = DeleteTicketCategoryMutation.Field()

    create_ticket_channel = CreateTicketChannelMutation.Field()
    update_ticket_channel = UpdateTicketChannelMutation.Field()
    delete_ticket_channel = DeleteTicketChannelMutation.Field()

    create_ticket_flag = CreateTicketFlagMutation.Field()
    update_ticket_flag = UpdateTicketFlagMutation.Field()
    delete_ticket_flag = DeleteTicketFlagMutation.Field()

    create_ticket_priority = CreateTicketPriorityMutation.Field()
    update_ticket_priority = UpdateTicketPriorityMutation.Field()
    delete_ticket_priority = DeleteTicketPriorityMutation.Field()

    create_ticket_involved_party = CreateTicketInvolvedPartyMutation.Field()
    update_ticket_involved_party = UpdateTicketInvolvedPartyMutation.Field()
    delete_ticket_involved_party = DeleteTicketInvolvedPartyMutation.Field()

    create_ticket_attachment_type = CreateTicketAttachmentTypeMutation.Field()
    update_ticket_attachment_type = UpdateTicketAttachmentTypeMutation.Field()
    delete_ticket_attachment_type = DeleteTicketAttachmentTypeMutation.Field()

    # Roteiro do MRR
    admit_ticket = AdmitTicketMutation.Field()
    reject_ticket = RejectTicketMutation.Field()
    resolve_ticket = ResolveTicketMutation.Field()


def on_bank_mutation(kwargs, k='uuid'):
    """
    This method is called on signal binding for scheme mutation
    """

    # get uuid from data
    ticket_uuid = kwargs['data'].get('uuid', None)
    if not ticket_uuid:
        return []
    # fetch the scheme object by uuid
    impacted_ticket = Ticket.objects.get(Q(uuid=ticket_uuid))
    # Create a mutation object
    TicketMutation.objects.create(Bank=impacted_ticket, mutation_id=kwargs['mutation_log_id'])
    return []


def on_ticket_mutation(**kwargs):
    uuids = kwargs["data"].get("uuids", [])
    if not uuids:
        uuid = kwargs["data"].get("ticket_uuid", None)
        uuids = [uuid] if uuid else []
    if not uuids:
        return []
    impacted_tickets = Ticket.objects.filter(uuid__in=uuids).all()
    for ticket in impacted_tickets:
        TicketMutation.objects.create(ticket=ticket, mutation_id=kwargs["mutation_log_id"])
    return []


def bind_signals():
    signal_mutation_module_validate[MODULE_NAME].connect(on_ticket_mutation)
