# A link's QuickBooks kind is qb_kind, as the kit's arguments name it (the Rails engine's
# 20261209000000 migration). The unique constraint on it is dropped and made again around the
# rename, so every Django version's migration state follows the column.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('qubesync', '0004_connection_type_and_company_file'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='quickbooksrecord',
            name='index_qube_quickbooks_records_on_record',
        ),
        migrations.RenameField(
            model_name='quickbooksrecord',
            old_name='kind',
            new_name='qb_kind',
        ),
        migrations.AddConstraint(
            model_name='quickbooksrecord',
            constraint=models.UniqueConstraint(fields=('connection', 'qb_kind', 'record_type', 'record_id'), name='index_qube_quickbooks_records_on_record'),
        ),
    ]
