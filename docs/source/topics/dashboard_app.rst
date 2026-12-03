.. _dashboard_app:

Dashboard App
=============

``slick_reporting.dashboard`` shows a dashboard of report widgets. A ``Dashboard`` holds ordered ``SavedWidget``
placements, and each widget names a report view by its URL name. Every widget renders through
``get_widget_from_url`` (see :ref:`widgets`), so it shows the report's chart, table or both.

Setup
-----

.. code-block:: python

    # settings.py
    INSTALLED_APPS = [
        # ...
        "slick_reporting",
        "slick_reporting.dashboard",
    ]

    # urls.py
    urlpatterns = [
        # ...
        path("dashboard/", include("slick_reporting.dashboard.urls")),
    ]

Then run ``python manage.py migrate``.

Declaring the dashboard
-----------------------

The dashboard with ``is_default=True`` and no user is the shared default. Create it in the Django admin, or in code,
for example in a data migration:

.. code-block:: python

    from slick_reporting.dashboard.models import Dashboard, SavedWidget

    sales = SavedWidget.objects.create(name="Monthly sales", report_url_name="monthly-sales", column_span=6)
    clients = SavedWidget.objects.create(
        name="Top clients", report_url_name="client-sales", display_chart=False, display_table=True, column_span=6
    )
    dashboard = Dashboard.objects.create(name="Main", is_default=True)
    dashboard.widgets.create(saved_widget=sales, order=0)
    dashboard.widgets.create(saved_widget=clients, order=1)

``SavedWidget`` fields:

* ``name``: the widget title.
* ``report_url_name``: the URL name of a report view, with its namespace if any (``"sales:monthly"``).
* ``chart_id``: the chart shown first, by its id in the report's ``chart_settings``.
* ``display_chart`` and ``display_table``: what the widget shows.
* ``column_span``: the widget width in a 12 column grid (6 is half a row).
* ``extra_params``: a query string sent to the report, e.g. ``start_date=2026-01-01&product_id=3``.
  Empty dates use the report's default date window.

A widget shows only to users who pass its report's access test (``test_func``).

The widget builder
------------------

Users edit their own dashboard at ``dashboard/edit/``: a preview of their dashboard and a library of saved widgets.
**Create widget** opens the widget builder.

.. image:: _static/srr-dashboard-widget-builder.png
    :alt: The widget builder with a report chosen

* **Report** lists the report views of the URLconf that the user passes ``test_func()`` for.
* **Chart**, **Width** and **Show** set ``chart_id``, ``column_span``, ``display_chart`` and ``display_table``.
* **Filters** is the report's own filter form. Its values are saved in ``extra_params``.
* **Widget name** is the widget title.

**Save widget** stores the ``SavedWidget`` and adds it to the preview. **Save dashboard** stores the placements.

.. image:: _static/srr-dashboard-editor.png
    :alt: The dashboard editor with two widgets in the preview

The first save creates a personal dashboard, which replaces the shared default for that user. With
``SLICK_REPORTING_DASHBOARD_ALLOW_EDIT = False`` in your settings, editing is closed and every user sees the shared
default.

On the admin index
------------------

``{% slick_dashboard %}`` renders the current user's dashboard in any template. For the
`django-jazzy-tabler <https://github.com/RamezIssac/django-jazzy-tabler>`_ admin index, add ``admin/index.html`` to
your project templates and extend the theme's own index:

.. code-block:: html+django

    {% extends "admin/index.html" %}
    {% load slick_reporting_tags slick_dashboard_tags %}

    {% block content %}
        <div class="col-12">{% slick_dashboard %}</div>
        {{ block.super }}
    {% endblock %}

    {% block extra_js %}
        {{ block.super }}
        {% include "slick_reporting/js_resources.html" %}
        {% get_charts_media "all" %}
    {% endblock %}

.. image:: _static/srr-dashboard-admin-index.png
    :alt: The dashboard on the django-jazzy-tabler admin index

.. note::

    Load the slick reporting scripts after the admin theme's jQuery, not before it, because a later jQuery replaces
    ``window.jQuery`` and drops the ``$.slick_reporting`` plugins. In django-jazzy-tabler that is the
    ``extra_js`` block.
