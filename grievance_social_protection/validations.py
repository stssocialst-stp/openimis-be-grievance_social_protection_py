import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from django.contrib.contenttypes.models import ContentType

from core.models import User
from core.validation import BaseModelValidation, ObjectExistsValidationMixin
from grievance_social_protection.models import Ticket, Comment, TicketPriority, TicketInvolvedParty


class TicketValidation(BaseModelValidation):
    OBJECT_TYPE = Ticket

    @classmethod
    def validate_create(cls, user, **data):
        errors = []

        unique_code_errors = validate_ticket_unique_code(data)
        for error in unique_code_errors:
            errors.append(ValidationError(error, code='unique_code_error'))
        for error in [*validate_title(data), *validate_reporter_details(data)]:
            errors.append(ValidationError(error, code='mrr_validation_error'))

        if errors:
            raise ValidationError(errors)

        super().validate_create(user, **data)

    @classmethod
    def validate_update(cls, user, **data):
        errors = []

        unique_code_errors = validate_ticket_unique_code(data)
        for error in unique_code_errors:
            errors.append(ValidationError(error, code='unique_code_error'))
        if data.get('is_anonymous'):
            for error in validate_anonymous_reporter(data):
                errors.append(ValidationError(error, code='mrr_validation_error'))

        if errors:
            raise ValidationError(errors)

        super().validate_update(user, **data)


class CommentValidation(ObjectExistsValidationMixin):
    OBJECT_TYPE = Comment

    @classmethod
    def validate_create(cls, user, **data):
        errors = [
            *validate_ticket_exists(data),
        ]
        if errors:
            raise ValidationError(errors)

    @classmethod
    def validate_resolve_grievance_by_comment(cls, user, **data):
        cls.validate_object_exists(data.get('id'))
        errors = []
        if errors:
            raise ValidationError(errors)


def validate_ticket_exists(data):
    ticket_id = data.get('ticket_id')
    if not Ticket.objects.filter(id=ticket_id).exists():
        return [{"message": _("validations.CommentValidation.validate_ticket_exists") % {"ticket_id": ticket_id}}]
    return []


def validate_resolution(data):
    """
    Validates that `value` is in the format '{days},{hours}'
    where days are in the range <0, 99) and hours are in the range <0, 24).
    """
    resolution = data.get('resolution')
    if not resolution:
        return None

    pattern = r"^(?P<days>[0-9]{1,2}),(?P<hours>[0-9]{1,2})$"
    match = re.match(pattern, resolution)
    if not match:
        return {"message": _("validations.TicketValidation.validate_resolution.invalid_format")}
    else:
        days = int(match.group("days"))
        hours = int(match.group("hours"))

        if not (0 <= days < 99):
            return {"message": _("validations.TicketValidation.validate_resolution.invalid_day_value")}
        if not (0 <= hours < 24):
            return {"message": _("validations.TicketValidation.validate_resolution.invalid_hour_value")}

    return None


def validate_commenter_exists(data):
    commenter_type = data.get('commenter_type')
    commenter_id = data.get('commenter_id')
    model_class = commenter_type.model_class()

    if not model_class.objects.filter(id=commenter_id).exists():
        return [{"message": _("validations.CommentValidation.validate_commenter_exists")}]

    return []


def validate_commenter_associated_with_ticket(data):
    commenter_type = data.get('commenter_type')
    commenter_id = data.get('commenter_id')

    model_class = commenter_type.model_class()
    commenter = model_class.objects.get(id=commenter_id)

    if isinstance(commenter, User):
        attending_staff_tickets = Ticket.objects.filter(attending_staff=commenter)
        if attending_staff_tickets.exists():
            return []

    reporter_tickets = Ticket.objects.filter(reporter_type=commenter_type, reporter_id=commenter_id)
    if reporter_tickets.exists():
        return []

    return [{"message": _("validations.CommentValidation.commenter_not_associated_with_ticket")}]


def user_associated_with_ticket(user):
    if isinstance(user, User):
        if Ticket.objects.filter(attending_staff=user).exists():
            return True
    return False


def validate_ticket_unique_code(data):
    code = data.get('code')
    ticket_id = data.get('id')

    if not code:
        return []

    ticket_queryset = Ticket.objects.filter(code=code)
    if ticket_id:
        ticket_queryset.exclude(id=ticket_id)
    if ticket_queryset.exists():
        return [{"message": _("validations.TicketValidation.validate_ticket_unique_code") % {"code": code}}]
    return []


def validate_reporter(data):
    reporter_type = data.get("reporter_type")
    reporter_id = data.get("reporter_id")

    if reporter_type and reporter_id:
        if reporter_type not in ["User", "Individual"]:
            return [{"message": _("validations.TicketValidation.invalid_reporter_type")}]

        try:
            content_type = ContentType.objects.get(model=reporter_type.lower())
        except Exception:
            return [{"message": _("validations.TicketValidation.reporter_type_invalid")}]

        try:
            content_type.get_object_for_this_type(id=reporter_id)
        except Exception:
            return [{"message": _("validations.TicketValidation.reporter_not_found")}]

        return []

    error_messages = []
    if not reporter_type:
        error_messages.append({"message": _("validations.TicketValidation.reporter_type_required")})
    if not reporter_id:
        error_messages.append({"message": _("validations.TicketValidation.reporter_id_required")})

    return error_messages


# =============================================================================
# Roteiro do MRR
# =============================================================================

REPORTER_DETAIL_FIELDS = (
    'reporter_name', 'reporter_dob', 'reporter_gender', 'reporter_phone', 'reporter_other_contact',
    'reporter_id_number', 'reporter_district_id', 'reporter_locality',
)
DISTRICT_LOCATION_TYPE = 'D'
HIGH_PRIORITY_CODE = 'ALTA'


def _message(text):
    return {"message": text}


def validate_title(data):
    if not (data.get('title') or '').strip():
        return [_message(_("O título da reclamação é obrigatório."))]
    return []


def validate_anonymous_reporter(data):
    filled = [field for field in REPORTER_DETAIL_FIELDS if data.get(field) not in (None, '')]
    if data.get('reporter_type') or data.get('reporter_id'):
        filled.append('reporter')
    if filled:
        return [_message(_("Reclamação anónima não pode ter dados do denunciante: %s") % ', '.join(filled))]
    return []


def validate_reporter_details(data):
    """
    Denunciante: anónimo (sem dados), beneficiário verificado (reporter_type/reporter_id)
    ou não verificado (nome, data de nascimento, género e distrito obrigatórios).
    """
    if data.get('is_anonymous'):
        return validate_anonymous_reporter(data)

    reporter_type = data.get('reporter_type')
    reporter_id = data.get('reporter_id')
    if reporter_type or reporter_id:
        if not (reporter_type and reporter_id):
            return [_message(_("O denunciante verificado precisa do tipo e do identificador."))]
        content_type = reporter_type if isinstance(reporter_type, ContentType) \
            else ContentType.objects.filter(model=str(reporter_type).lower()).first()
        if content_type is None or not content_type.model_class().objects.filter(id=reporter_id).exists():
            return [_message(_("Denunciante verificado não encontrado."))]
        return []

    errors = []
    required = {
        'reporter_name': _("nome"),
        'reporter_dob': _("data de nascimento"),
        'reporter_gender': _("género"),
        'reporter_district_id': _("distrito"),
    }
    missing = [label for field, label in required.items() if data.get(field) in (None, '')]
    if missing:
        errors.append(_message(_("Dados do denunciante em falta: %s") % ', '.join(missing)))
    gender = data.get('reporter_gender')
    if gender and gender not in Ticket.Gender.values:
        errors.append(_message(_("Género inválido: %s") % gender))
    district_id = data.get('reporter_district_id')
    if district_id not in (None, ''):
        from location.models import Location
        if not Location.objects.filter(id=district_id, type=DISTRICT_LOCATION_TYPE, validity_to__isnull=True).exists():
            errors.append(_message(_("O distrito do denunciante não existe.")))
    return errors


def _status_errors(ticket, allowed, action):
    if ticket is None:
        return [_message(_("Reclamação não encontrada."))]
    if ticket.status not in allowed:
        return [_message(_("Não é possível %(action)s uma reclamação no estado %(status)s.")
                         % {"action": action, "status": ticket.status})]
    return []


def validate_admission(ticket, data):
    from core.models import Role
    errors = _status_errors(ticket, [Ticket.TicketStatus.RECEIVED], _("admitir"))
    if errors:
        return errors
    priority = TicketPriority.objects.filter(id=data.get('priority_id'), validity_to__isnull=True).first()
    if priority is None:
        errors.append(_message(_("A prioridade é obrigatória.")))
    if not Role.objects.filter(id=data.get('functional_area_id'), validity_to__isnull=True).exists():
        errors.append(_message(_("A área funcional é obrigatória.")))
    involves_children = data.get('involves_children')
    if involves_children is None:
        involves_children = ticket.involves_children
    if involves_children and priority is not None and priority.codigo != HIGH_PRIORITY_CODE:
        errors.append(_message(_("Reclamações que envolvem crianças têm de ter prioridade Alta.")))
    return errors


def validate_rejection(ticket, data):
    errors = _status_errors(ticket, [Ticket.TicketStatus.RECEIVED], _("rejeitar"))
    if errors:
        return errors
    if not (data.get('rejection_reason') or '').strip():
        errors.append(_message(_("O motivo da rejeição é obrigatório.")))
    return errors


def validate_resolution_close(ticket, data, user, user_role_ids):
    errors = _status_errors(
        ticket, [Ticket.TicketStatus.OPEN, Ticket.TicketStatus.IN_PROGRESS], _("resolver"))
    if errors:
        return errors
    if not (data.get('agreements') or '').strip():
        errors.append(_message(_("A descrição dos acordos é obrigatória.")))
    party_ids = set(data.get('involved_party_ids') or [])
    if not party_ids:
        errors.append(_message(_("Indique pelo menos um envolvido na resolução.")))
    elif TicketInvolvedParty.objects.filter(id__in=party_ids, validity_to__isnull=True).count() != len(party_ids):
        errors.append(_message(_("Há envolvidos que não existem.")))
    if not getattr(user, 'is_imis_admin', False) and ticket.functional_area_id not in user_role_ids:
        errors.append(_message(_("Só a área funcional atribuída pode resolver esta reclamação.")))
    return errors
