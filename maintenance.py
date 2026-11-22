import argparse
import getpass
import sys

from schoolsite import create_app, db
from schoolsite.operations import restore_backup, run_maintenance, save_smtp_password, scheduled_backup, send_test_email


def main():
    parser = argparse.ArgumentParser(description="School website backup and recovery")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("backup", help="Create a protected backup now")
    commands.add_parser("run", help="Run due backups and queued email once")
    test = commands.add_parser("email-test", help="Send one test email using data/school.env or SMTP environment variables")
    test.add_argument("recipient")
    commands.add_parser("email-password", help="Set the SMTP app password without printing it")
    restore = commands.add_parser("restore", help="Restore a trusted backup into a new, unused data folder")
    restore.add_argument("archive")
    restore.add_argument("destination")
    off = commands.add_parser("two-step-off", help="Turn off two-step sign-in for an account you control (for example after losing the phone)")
    off.add_argument("username")
    args = parser.parse_args()
    try:
        if args.command == "restore":
            print("Restored to", restore_backup(args.archive, args.destination))
            print("Set SCHOOL_DATA to this folder and restart. Existing data was not changed. Unsent email is held for review.")
        else:
            app = create_app()
            with app.app_context():
                if args.command == "backup":
                    print(scheduled_backup(force=True))
                elif args.command == "email-test":
                    print(send_test_email(args.recipient))
                elif args.command == "email-password":
                    print(save_smtp_password(getpass.getpass("SMTP app password (typing stays hidden): ")))
                elif args.command == "two-step-off":
                    name = args.username.strip().lower()
                    row = db.one("SELECT id FROM admins WHERE username=?", (name,))
                    if not row:
                        sys.exit(f"No admin account called {name!r}. Nothing changed.")
                    db.execute("UPDATE admins SET totp_enabled=0,totp_secret=NULL,recovery_hashes=NULL,totp_last_counter=0,"
                               "session_version=session_version+1 WHERE id=?", (row["id"],))
                    print(f"Two-step sign-in is off for {name}. Sign in with the password, then set it up again.")
                else:
                    run_maintenance()
                    print("Maintenance cycle finished. Check Admin > Backups and delivery for results.")
    except (ValueError, OSError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
