from django.core.exceptions import PermissionDenied

from apps.organizations.permissions import user_can_manage_events


def require_staff(actor):
    if not (getattr(actor, 'is_authenticated', False) and actor.is_staff):
        raise PermissionDenied('Only platform admins can do this.')


def user_can_edit_event(user, event):
    if not getattr(user, 'is_authenticated', False) or event.deleted_at:
        return False
    if event.organization_id is None:
        return event.host_user_id == user.pk
    return user_can_manage_events(user, event.organization)


def user_can_assign_checkin_staff(user, event):
    return bool(not event.deleted_at and event.organization_id and user_can_manage_events(user, event.organization))
