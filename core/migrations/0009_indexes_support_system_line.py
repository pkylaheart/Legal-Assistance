from django.db import migrations, models


class Migration(migrations.Migration):
    """Indexes for the lists that filter or sort, and a 'System' line type for the support chat."""

    dependencies = [
        ('core', '0008_remove_legalrequest_one_live_booking_per_slot_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='supportmessage',
            name='sender',
            field=models.CharField(choices=[('user', 'Citizen'), ('bot', 'AI helper'), ('staff', 'Staff'), ('sys', 'System')], max_length=10),
        ),
        migrations.AddIndex(
            model_name='legalrequest',
            index=models.Index(fields=['user', 'kind', 'updated_at'], name='core_req_user_kind_idx'),
        ),
        migrations.AddIndex(
            model_name='legalrequest',
            index=models.Index(fields=['status', 'updated_at'], name='core_req_status_upd_idx'),
        ),
        migrations.AddIndex(
            model_name='legalrequest',
            index=models.Index(fields=['kind', 'appointment_date'], name='core_req_kind_appt_idx'),
        ),
        migrations.AddIndex(
            model_name='legalrequest',
            index=models.Index(fields=['updated_at'], name='core_req_updated_idx'),
        ),
        migrations.AddIndex(
            model_name='message',
            index=models.Index(fields=['request', 'created_at'], name='core_msg_req_created_idx'),
        ),
        migrations.AddIndex(
            model_name='notification',
            index=models.Index(fields=['user', 'is_read'], name='core_notif_user_read_idx'),
        ),
        migrations.AddIndex(
            model_name='notification',
            index=models.Index(fields=['user', 'created_at'], name='core_notif_user_new_idx'),
        ),
        migrations.AddIndex(
            model_name='statushistory',
            index=models.Index(fields=['request', 'created_at'], name='core_hist_req_idx'),
        ),
        migrations.AddIndex(
            model_name='supportchat',
            index=models.Index(fields=['user', 'is_closed', 'updated_at'], name='core_chat_user_open_idx'),
        ),
        migrations.AddIndex(
            model_name='supportmessage',
            index=models.Index(fields=['chat', 'created_at'], name='core_supmsg_chat_idx'),
        ),
    ]
