from django.db import migrations


def set_collation(schema_editor, collation):
    if schema_editor.connection.vendor != "mysql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            "ALTER TABLE `members_googleidentity` MODIFY `subject` varchar(255) "
            f"{collation} NOT NULL"
        )


def use_binary_collation(apps, schema_editor):
    set_collation(schema_editor, "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin")


def use_default_collation(apps, schema_editor):
    set_collation(schema_editor, "")


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0002_google_accounts"),
    ]

    operations = [
        migrations.RunPython(use_binary_collation, use_default_collation),
    ]
