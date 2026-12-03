from django.urls import reverse

from .models import Notification

Type = Notification.Type


def describe_notification(notification: Notification) -> dict:
    """The headline, detail line and link for one row, built from its type and payload."""
    event = notification.event
    organization = notification.organization
    title = event.title if event else 'an event'
    org_name = organization.name if organization else 'An organization'
    payload = notification.payload or {}
    detail = ''

    if notification.type == Type.RSVP_CONFIRMED:
        headline = f"You're going to {title}"
    elif notification.type == Type.WAITLIST_JOINED:
        headline = f"You're on the waitlist for {title}"
        if payload.get('position'):
            detail = f"Your position is {payload['position']}."
    elif notification.type == Type.WAITLIST_PROMOTED:
        headline = f"A spot opened up. You're going to {title}"
    elif notification.type == Type.WAITLIST_HEADS_UP:
        headline = f"You're still on the waitlist for {title}"
        detail = 'The event is about a day away.'
    elif notification.type == Type.WAITLIST_CLOSED:
        headline = f'The waitlist for {title} is now closed'
    elif notification.type == Type.EVENT_UPDATED:
        headline = f'{title} was updated'
        if payload.get('changed'):
            detail = f"The {payload['changed']} changed."
    elif notification.type == Type.EVENT_CANCELLED:
        headline = f'{title} was cancelled'
        detail = payload.get('reason', '')
    elif notification.type == Type.REMINDER:
        headline = f'{title} starts soon'
    elif notification.type == Type.ORG_INVITE:
        headline = f"You were added to {org_name}"
        if payload.get('role'):
            detail = f"Your role is {payload['role']}."
    elif notification.type == Type.FOLLOWED_ORG_NEW_EVENT:
        headline = f'{org_name} posted a new event: {title}'
    elif notification.type == Type.REPORT_REVIEWED:
        headline = f'We reviewed your report on {title}'
        if payload.get('decision') == 'actioned':
            detail = 'We took the event down. Thanks for letting us know.'
        else:
            detail = "We didn't find a problem, so the event stays up. Thanks for letting us know."
    elif notification.type == Type.EVENT_REPORTED:
        headline = f'New report to review: {title}'
        if payload.get('reason'):
            detail = f"Reason: {payload['reason']}."
    elif notification.type == Type.EVENT_TAKEN_DOWN:
        headline = f'{title} is no longer available'
        detail = "Our team took it down, so please don't plan on going. We'll tell you if it comes back."
    elif notification.type == Type.EVENT_RESTORED:
        headline = f'{title} is back'
        detail = 'The host made changes, so check the details. Your response is still saved.'
    elif notification.type == Type.HOST_EVENT_TAKEN_DOWN:
        headline = f'We took down {title}'
        if payload.get('reasons'):
            detail = f"Reported for: {', '.join(payload['reasons'])}. "
        detail += 'To put it back up, edit it and submit it for review.'
    elif notification.type == Type.HOST_EDIT_REVIEWED and payload.get('decision') == 'approved':
        headline = f'{title} is live again'
        detail = 'We approved your changes.'
    elif notification.type == Type.HOST_EDIT_REVIEWED:
        headline = f"We didn't approve your changes to {title}"
        detail = f"{payload['note']} " if payload.get('note') else ''
        detail += 'You can edit it and submit it again.'
    elif notification.type == Type.EVENT_RESUBMITTED:
        headline = f'Edited event to review: {title}'
    else:
        headline = notification.get_type_display()

    if notification.type == Type.EVENT_REPORTED:
        url = reverse('staff_reports')
    elif notification.type == Type.EVENT_RESUBMITTED:
        url = f"{reverse('staff_reports')}?tab=edited"
    elif notification.type == Type.HOST_EVENT_TAKEN_DOWN or (
            notification.type == Type.HOST_EDIT_REVIEWED and payload.get('decision') == 'rejected'):
        url = f"{reverse('my_events')}?tab=drafts"
    elif notification.type == Type.EVENT_TAKEN_DOWN:
        url = reverse('list_notifications')  # Attendees can't open the event page while it's down.
    elif notification.type == Type.REPORT_REVIEWED and payload.get('decision') == 'actioned':
        url = reverse('list_notifications')  # The event page is gone once it's unpublished.
    elif event:
        url = reverse('event_detail', args=[event.slug])
    elif organization:
        url = reverse('show_organization_profile', args=[organization.slug])
    else:
        url = reverse('list_notifications')
    return {
        'notification': notification,
        'headline': headline,
        'detail': detail,
        'url': url,
        'is_unread': notification.read_at is None,
    }
