from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from users.models import Account


class Command(BaseCommand):
    help = "Create the single Main User account."

    def handle(self, *args, **options):
        User = get_user_model()

        # Check whether a Main User already exists.
        if Account.objects.filter(role=Account.Role.MAIN_USER).exists():
            raise CommandError("A Main User account already exists.")

        username = input("Username: ").strip()
        email = input("Email: ").strip()
        full_name = input("Full name: ").strip()

        if not username:
            raise CommandError("Username cannot be empty.")

        if not email:
            raise CommandError("Email cannot be empty.")

        if User.objects.filter(username=username).exists():
            raise CommandError(f'The username "{username}" is already taken.')

        password = getpass("Password: ")
        password_confirmation = getpass("Confirm password: ")

        if not password:
            raise CommandError("Password cannot be empty.")

        if password != password_confirmation:
            raise CommandError("The passwords do not match.")

        # Apply the password validators configured in settings.py.
        try:
            validate_password(password)
        except ValidationError as error:
            raise CommandError("\n".join(error.messages))

        try:
            with transaction.atomic():
                # Create the Django authentication user.
                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=password,
                )

                # Create the application-level account.
                Account.objects.create(
                    user=user,
                    role=Account.Role.MAIN_USER,
                    full_name=full_name,
                )

        except IntegrityError:
            raise CommandError(
                "The Main User could not be created. "
                "Check whether a Main User already exists or whether "
                "the username is already in use."
            )

        self.stdout.write(
            self.style.SUCCESS(
                f'Main User "{username}" was created successfully.'
            )
        )