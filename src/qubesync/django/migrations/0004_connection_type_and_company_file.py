# A connection's type and a run's headline (the Rails engine's 20261031000000 migration), and a
# switch to another company file (its 20261124000000): when it was and its revision, and which
# QuickBooks links are the old file's until checked (stale_since), missing from the new one
# (missing_since), or on it under another name (review_since, review_name). Rows from before get
# "realtime", the type onboarding made then; the connection's next event corrects one that isn't.

from django.db import migrations, models


# Django drops a field's default from the column once AddField has filled the rows, so code from
# before this migration (which doesn't send connection_type) couldn't insert a connection between
# the migrate and the deploy. Keep DEFAULT 'realtime' in the database, as Rails and the
# SQLAlchemy models do. SQLite can't alter a column's default; it's left as Django makes it.
DEFAULTS = {
    "postgresql": "ALTER TABLE qube_connections ALTER COLUMN connection_type SET DEFAULT 'realtime'",
    "mysql": "ALTER TABLE qube_connections ALTER connection_type SET DEFAULT 'realtime'",
}


def keep_connection_type_default(apps, schema_editor):
    sql = DEFAULTS.get(schema_editor.connection.vendor)
    if sql:
        schema_editor.execute(sql)


class Migration(migrations.Migration):

    dependencies = [
        ('qubesync', '0003_sync_marks_and_requests'),
    ]

    operations = [
        migrations.AddField(
            model_name='connection',
            name='connection_type',
            field=models.CharField(choices=[('realtime', 'realtime'), ('standard', 'standard'), ('simulated', 'simulated')], default='realtime', max_length=20),
        ),
        migrations.RunPython(keep_connection_type_default, migrations.RunPython.noop),
        migrations.AddField(
            model_name='connection',
            name='company_file_changed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='connection',
            name='company_file_revision',
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='run',
            name='headline',
            field=models.TextField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='quickbooksrecord',
            name='stale_since',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='quickbooksrecord',
            name='missing_since',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='quickbooksrecord',
            name='review_since',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='quickbooksrecord',
            name='review_name',
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
    ]
