.. _how_to:

=======
How To
=======
In this section we will go over some of the frequent tasks you will need to do when using ReportView.


Customize the form
==================

The filter form is automatically generated for convenience
but you can override it and add your own Form.

The system expect that the form used with the ``ReportView`` to implement the ``slick_reporting.forms.BaseReportForm`` interface.
The interface is simple, only 3 mandatory methods to implement, The rest are mandatory only if you are working with a crosstab report or a time series report.

#. get_filters: return the filters to be used in the report in a tuple
   The first element is a list of Q filters (is any)
   The second element is a dict of filters to be used in the queryset
   These filters will be passed to the report_model.objects.filter(*q_filters, **kw_filters)

#. get_start_date: return the start date to be used in the report

#. get_end_date: return the end date to be used in the report



.. code-block:: python

    # forms.py
    from slick_reporting.forms import BaseReportForm


    class RequestFilterForm(BaseReportForm, forms.Form):

        SECURE_CHOICES = (
            ("all", "All"),
            ("secure", "Secure"),
            ("non-secure", "Not Secure"),
        )

        start_date = forms.DateField(
            required=False,
            label="Start Date",
            widget=forms.DateInput(attrs={"type": "date"}),
        )
        end_date = forms.DateField(
            required=False, label="End Date", widget=forms.DateInput(attrs={"type": "date"})
        )
        secure = forms.ChoiceField(
            choices=SECURE_CHOICES, required=False, label="Secure", initial="all"
        )
        method = forms.CharField(required=False, label="Method")

        other_people_only = forms.BooleanField(
            required=False, label="Show requests from other People Only"
        )

        def __init__(self, request=None, *args, **kwargs):
            self.request = request
            super().__init__(*args, **kwargs)
            self.fields["start_date"].initial = datetime.date.today()
            self.fields["end_date"].initial = datetime.date.today()

        def get_filters(self):
            q_filters = []
            kw_filters = {}

            if self.cleaned_data["secure"] == "secure":
                kw_filters["is_secure"] = True
            elif self.cleaned_data["secure"] == "non-secure":
                kw_filters["is_secure"] = False
            if self.cleaned_data["method"]:
                kw_filters["method"] = self.cleaned_data["method"]
            if self.cleaned_data["response"]:
                kw_filters["response"] = self.cleaned_data["response"]
            if self.cleaned_data["other_people_only"]:
                q_filters.append(~Q(user=self.request.user))

            return q_filters, kw_filters

        def get_start_date(self):
            return self.cleaned_data["start_date"]

        def get_end_date(self):
            return self.cleaned_data["end_date"]

For a complete reference of the ``BaseReportForm`` interface, check :ref:`filter_form_customization`


.. _custom_date_filter:

Report on records with a start and an end date
----------------------------------------------
A report keeps the rows whose start date field is on or after the report start and whose end date field is on or
before the report end. Records that run over a period, such as subscriptions with an empty end date while they run,
need a different rule: a record counts in every window it overlaps.

``ReportGenerator.get_date_filters(start_date, end_date, column=None)`` builds the date filter for the report rows
and for every computation column, including each time series period and crosstab column. It returns a list of ``Q``
objects and a dict of lookups, and ``end_date`` is exclusive. Override it on a generator subclass and set
``report_generator_class`` on the view:

.. code-block:: python

    from django.db import models
    from django.db.models import Q, Sum

    from slick_reporting.fields import ComputationField
    from slick_reporting.generator import ReportGenerator
    from slick_reporting.views import ReportView


    class Subscription(models.Model):
        plan = models.CharField(max_length=20)
        start_date = models.DateField()
        # empty while the subscription runs
        end_date = models.DateField(null=True, blank=True)
        amount = models.IntegerField()


    amount = ComputationField.create(Sum, "amount", name="amount_sum")


    class OverlapReportGenerator(ReportGenerator):
        def get_date_filters(self, start_date, end_date, column=None):
            starts_before_end = Q(start_date__lt=end_date)
            ends_after_start = Q(end_date__gte=start_date) | Q(end_date__isnull=True)
            return [starts_before_end, ends_after_start], {}


    class SubscriptionsPerMonth(ReportView):
        report_model = Subscription
        report_generator_class = OverlapReportGenerator
        start_date_field_name = "start_date"
        end_date_field_name = "end_date"
        group_by = "plan"
        columns = ["plan", amount]
        time_series_pattern = "monthly"
        time_series_columns = [amount]

A subscription from March 10 to May 20 counts in March, April and May, and one with an empty end date counts in every
month from its start. The monthly columns show what runs in each month and do not add up to the ``amount_sum``
column.

``column`` is ``None`` for the report rows. For a computation column it is the parsed column: its ``name``, its
``ref`` (the ``ComputationField`` class) and, in a time series, the period's ``start_date`` and ``end_date``.

Note: return the ``<start field>__gte`` lookup in the dict for a report with an opening balance column (``__fb__``,
``__balance__``) and not only ``Q`` objects, because the opening balance moves that lookup to before the report
start and raises ``ImproperlyConfigured`` without it.


Use the report view in our own template
---------------------------------------
To use the report template with your own project templates, you simply need to override the ``slick_reporting/base.html`` template to make it extends your own base template
You only need to have a ``{% block content %}`` in your base template to be able to use the report template
and a ``{% block extrajs %}`` block to add the javascript implementation.


The example below assumes you have a ``base.html`` template in your project templates folder and have a content block and a project_extrajs block in it.

.. code-block:: html

    {% extends "base.html" %}
    {% load static %}

    {% block content %}

    {% endblock %}

    {% block project_extrajs %}
        {% include "slick_reporting/js_resources.html" %}
        {% block extrajs %}
        {% endblock %}

    {% endblock %}


Work with tree data & Nested categories
---------------------------------------





Change the report structure in response to User input
-----------------------------------------------------


Create your own Chart Engine
-----------------------------

Create a Custom ComputationField and reuse it
---------------------------------------------



Add a new chart engine
----------------------


Add an exporting option
-----------------------



Work with categorical data
--------------------------

How to create a custom ComputationField
---------------------------------------


create custom columns
---------------------


format numbers in the datatable


custom group by
custom time series periods
custom crosstab reports

.. toctree::
   :maxdepth: 2
   :caption: Topics:
   :titlesonly:


   customize_frontend


