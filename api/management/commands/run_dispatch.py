from time import sleep

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from api.dispatch import run_dispatch_batch


class Command(BaseCommand):
    help = "Process orders waiting for rider offers."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Process one batch and exit.")

    def handle(self, *args, **options):
        """Poll the queue from its own process, outside web requests."""
        try:
            while True:
                close_old_connections()
                processed = run_dispatch_batch()
                if options["once"]:
                    self.stdout.write(f"Checked {processed} due dispatch jobs.")
                    return
                sleep(0.5)
        except KeyboardInterrupt:
            self.stdout.write("Dispatch worker stopped.")
