"""Drop the bundled demo.

The app no longer ships a dataset. The demo was built by ``seed_demo`` from
committed CSVs and read its daily values from ``.cache``; both are gone, so any
demo row left behind would point at files that no longer exist. Delete those
rows while the flag still exists, then drop the column.
"""

from django.db import migrations, models


def delete_demo_datasets(apps, schema_editor):
    Dataset = apps.get_model("datasets", "Dataset")
    Dataset.objects.filter(is_demo=True).delete()


def noop(apps, schema_editor):
    """Reversing cannot recreate the demo; the data it needs is not in the repo."""


class Migration(migrations.Migration):

    dependencies = [
        ("datasets", "0002_parametergroup_require_canonical"),
    ]

    operations = [
        migrations.RunPython(delete_demo_datasets, noop),
        migrations.RemoveField(model_name="dataset", name="is_demo"),
    ]
