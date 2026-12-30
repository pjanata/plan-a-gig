from django.db import migrations


TABLES = (
    "catalog_sourcefolder",
    "catalog_tracksource",
    "catalog_importfolder",
    "catalog_importtrack",
)


def set_collation(schema_editor, collation):
    if schema_editor.connection.vendor != "mysql":
        return
    with schema_editor.connection.cursor() as cursor:
        for table in TABLES:
            cursor.execute(
                f"ALTER TABLE `{table}` MODIFY `external_id` varchar(255) "
                f"{collation} NOT NULL"
            )


def use_binary_collation(apps, schema_editor):
    set_collation(schema_editor, "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin")


def use_default_collation(apps, schema_editor):
    set_collation(schema_editor, "")


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0003_remove_importbatch_one_draft_per_discovery_and_more"),
    ]

    operations = [
        migrations.RunPython(use_binary_collation, use_default_collation),
    ]
