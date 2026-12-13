from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth import get_user_model
from users.models import Account

class Command(BaseCommand):
    help = "Set an existing WAD account's application role. Django staff/superuser privileges are not changed."
    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("role", choices=[x for x, _ in Account.Role.choices])
    def handle(self, *args, **opts):
        User = get_user_model()
        try: user = User.objects.get(username=opts["username"])
        except User.DoesNotExist: raise CommandError("User does not exist.")
        account, _ = Account.objects.get_or_create(user=user)
        account.role = opts["role"]
        account.save(update_fields=["role"])
        self.stdout.write(self.style.SUCCESS(f"{user.username} application role set to {account.role}. Django Admin privileges were not changed."))
