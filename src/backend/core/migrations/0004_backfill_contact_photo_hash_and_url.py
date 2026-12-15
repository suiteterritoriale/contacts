"""Fill ``photo_hash`` and ``photo_url`` of the contacts that have a photo.

The database computes the values, so no photo goes through Python. Each
batch commits on its own: the migration is not atomic, and it can run again.
"""

from django.db import migrations

BATCH_SIZE = 1000

# The same values as core.services.photos.photo_hash and photo_url.
BACKFILL = """
WITH batch AS (
    SELECT id FROM contacts_contact
    WHERE photo <> '' AND id > %s
    ORDER BY id
    LIMIT %s
)
UPDATE contacts_contact AS contact SET
    photo_hash = CASE
        WHEN contact.photo LIKE 'data:%%'
        THEN encode(sha256(convert_to(contact.photo, 'UTF8')), 'hex')
        ELSE ''
    END,
    photo_url = CASE
        WHEN contact.photo LIKE 'https://%%' THEN contact.photo ELSE ''
    END
FROM batch
WHERE contact.id = batch.id
RETURNING contact.id
"""


def backfill(apps, schema_editor):  # pylint: disable=unused-argument
    """Set the photo fields, one batch of contacts at a time."""
    last_id = "00000000-0000-0000-0000-000000000000"
    while True:
        with schema_editor.connection.cursor() as cursor:
            cursor.execute(BACKFILL, [last_id, BATCH_SIZE])
            ids = [row[0] for row in cursor.fetchall()]
        if not ids:
            return
        last_id = max(ids)


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("core", "0003_contact_photo_hash_and_url"),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop, elidable=True),
    ]
