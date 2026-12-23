"""The report form's foreign key filters accept the value their own options carry."""

from django.test import TestCase

from slick_reporting.forms import report_form_factory

from .models import Client, SimpleSales2, VipClient, VipSale


class TestForeignKeyFilterField(TestCase):
    """A foreign key filter accepts the value its own option carries."""

    def test_key_to_a_multi_table_child_accepts_its_id(self):
        """The key to a child model, whose primary key is a parent link, validates and filters by the child's id."""
        vip = VipClient.objects.create(name="Vip", slug="vip", notes="")
        form = report_form_factory(VipSale)(data={"client_id": [vip.pk]})
        self.assertEqual(form.fields["client_id"].prepare_value(vip), vip.pk)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.get_filters(), (None, {"client_id__in": [vip.pk]}))

    def test_key_with_a_to_field_accepts_that_field(self):
        """The key with ``to_field="name"`` still takes the client's name."""
        client = Client.objects.create(name="Named", slug="named", notes="")
        form = report_form_factory(SimpleSales2)(data={"client_id": ["Named"]})
        self.assertEqual(form.fields["client_id"].prepare_value(client), "Named")
        self.assertTrue(form.is_valid(), form.errors)
