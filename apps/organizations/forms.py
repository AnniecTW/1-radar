from django import forms
from django.core import signing

from apps.ai import moderation

from .models import Organization

MAX_LOGO_BYTES = 2 * 1024 * 1024
PENDING_LOGO_SALT = 'organizations.pending_logo'
PENDING_LOGO_MAX_AGE = 60 * 60 * 24


class OrganizationForm(forms.Form):
    name = forms.CharField(max_length=150)
    org_type = forms.ChoiceField(choices=Organization.OrgType.choices)
    description = forms.CharField(max_length=2000, required=False)
    logo = forms.ImageField(required=False)
    clear_logo = forms.BooleanField(required=False)
    contact_email = forms.EmailField(max_length=254)
    website_url = forms.URLField(max_length=255, required=False)
    instagram_url = forms.URLField(max_length=255, required=False)
    # A logo already uploaded on an earlier try that had errors, as a signed storage name.
    pending_logo = forms.CharField(required=False, widget=forms.HiddenInput)

    def clean_pending_logo(self):
        token = self.cleaned_data.get('pending_logo')
        if not token:
            return ''
        try:
            name = signing.loads(token, salt=PENDING_LOGO_SALT, max_age=PENDING_LOGO_MAX_AGE)
        except signing.BadSignature:
            return ''
        return name if isinstance(name, str) and name.startswith('organization_logos/') else ''

    def clean_logo(self):
        logo = self.cleaned_data.get('logo')
        if logo and logo.size > MAX_LOGO_BYTES:
            raise forms.ValidationError('Logo must be 2 MB or smaller.')
        if logo:
            moderation.validate_uploaded_image(logo)
        return logo

    def clean(self):
        data = super().clean()
        text_check = moderation.check_text(data.get('name'), data.get('description'))
        if text_check.blocked:
            self.add_error(None, moderation.blocked_message(text_check, "organization's name or description")
                           + ' Edit it, then save again.')
        return data


class VerificationRequestForm(forms.Form):
    note = forms.CharField(max_length=1000, required=False)


class AddMemberForm(forms.Form):
    email = forms.EmailField(max_length=254)
    role = forms.ChoiceField(choices=[
        ('admin', 'Admin'),
        ('checkin_staff', 'Check-in staff'),
    ])


class MemberRoleForm(forms.Form):
    role = forms.ChoiceField(choices=[('admin', 'Admin'), ('checkin_staff', 'Check-in staff')])


class DeleteOrganizationForm(forms.Form):
    confirm_name = forms.CharField(max_length=120)
