from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.urls import NoReverseMatch, reverse

INVOICE_GROUP = 'Invoice Admin'


class Command(BaseCommand):
    help = 'Create an invoice admin user (no access to /admin/), like createsuperuser.'

    def add_arguments(self, parser):
        parser.add_argument('--username')
        parser.add_argument('--email', default='')
        parser.add_argument('--password', help='Skip the prompt (not recommended on shared machines)')

    def handle(self, *args, **opts):
        User = get_user_model()
        uf = User.USERNAME_FIELD

        username = opts['username']
        while not username:
            username = input(f'{uf.capitalize()}: ').strip()

        if User._default_manager.filter(**{uf: username}).exists():
            raise CommandError(f'User "{username}" already exists.')

        email = opts['email']
        if uf == 'email':
            email = username                      # username field is the email itself
        elif not opts['username']:
            email = input('Email address (optional): ').strip()

        password = opts['password']
        if not password:
            while True:
                password = getpass('Password: ')
                again = getpass('Password (again): ')
                if password != again:
                    self.stderr.write('Passwords do not match. Try again.')
                    continue
                try:
                    validate_password(password)
                except ValidationError as e:
                    self.stderr.write('\n'.join(e.messages))
                    ans = input('Bypass password validation and create user anyway? [y/N]: ')
                    if ans.lower() != 'y':
                        continue
                break

        extra = {} if uf == 'email' else {'email': email}
        user = User._default_manager.create_user(**{uf: username}, password=password, **extra)
        user.is_staff = False
        user.is_superuser = False
        user.save()

        group, _ = Group.objects.get_or_create(name=INVOICE_GROUP)
        user.groups.add(group)

        try:
            login_path = reverse('invoices:login')
        except NoReverseMatch:
            login_path = '/invoice-login/'

        self.stdout.write(self.style.SUCCESS(
            f'Invoice admin "{username}" created. Login at {login_path}'))