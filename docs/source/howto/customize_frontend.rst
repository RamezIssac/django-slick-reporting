Charting and Front End Customization
=====================================



The ajax response structure
---------------------------

Understanding how the response is structured is imperative in order to customize how the report is displayed on the front end

.. note::

    **Breaking change**: The ``data`` section of the response is now **columnar**:
    a dictionary mapping each column name to a list holding one value per row,
    instead of a list of row objects where every row repeats every column key.
    If you consume the JSON response directly, update your code accordingly.
    The number of rows is the length of any of the column value lists.

Let's have a look

.. code-block:: python


    # Ajax response or `report_results` template context variable.
    response = {
        # the report slug, defaults to the class name all lower
        "report_slug": "",
        # a dictionary mapping each column name to a list of its values, one per row.
        # ie: len(response["data"]["name"]) == the number of rows in the report
        "data": {
            "name": ["Product 1", "Product 2"],
            "quantity__sum": ["1774", "1878"],
            "value__sum": ["8758", "3000"],
            "field_x": ["value_x", "value_x"],
        },
        # A list explaining the columns/keys in the data results.
        # ie: list(response["data"].keys()) == [col["name"] for col in response["columns"]]
        # It contains needed information about verbose name , if summable and hints about the data type.
        # A time series column also has "period": {"start": date, "end": date}, its first and last included day.
        "columns": [
            {
                "name": "name",
                "computation_field": "",
                "verbose_name": "Name",
                "visible": True,
                "type": "CharField",
                "is_summable": False,
            },
            {
                "name": "quantity__sum",
                "computation_field": "",
                "verbose_name": "Quantities Sold",
                "visible": True,
                "type": "number",
                "is_summable": True,
            },
            {
                "name": "value__sum",
                "computation_field": "",
                "verbose_name": "Value $",
                "visible": True,
                "type": "number",
                "is_summable": True,
            },
        ],
        # Contains information about the report as whole if it's time series or a a crosstab
        # And what's the actual and verbose names of the time series or crosstab specific columns.
        "metadata": {
            "time_series_pattern": "",
            "time_series_column_names": [],
            "time_series_column_verbose_names": [],
            "crosstab_model": "",
            "crosstab_column_names": [],
            "crosstab_column_verbose_names": [],
            # The index of the row of the records without a group value (``empty_group_row``), or None.
            "empty_group_row": None,
        },
        # A mirror of the set charts_settings on the ReportView
        # ``ReportView`` populates the id and the `engine_name' if not set
        "chart_settings": [
            {
                "type": "pie",
                "engine_name": "highcharts",
                "data_source": ["quantity__sum"],
                "title_source": ["name"],
                "title": "Pie Chart (Quantities)",
                "id": "pie-0",
            },
            {
                "type": "bar",
                "engine_name": "chartsjs",
                "data_source": ["value__sum"],
                "title_source": ["name"],
                "title": "Column Chart (Values)",
                "id": "bar-1",
            },
        ],
    }


The ajax response structure
---------------------------

Understanding how the response is structured is imperative in order to customize how the report is displayed on the front end

Let's have a look

.. code-block:: python


    # Ajax response or `report_results` template context variable.
    response = {
        "report_slug": "",  # the report slug, defaults to the class name all lower
        "data": {},  # a dictionary mapping each column name to a list of its values, one per row (columnar)
        "columns": [],  # A list explaining the columns/keys in the data results.
        # ie: list(response["data"].keys()) == [col["name"] for col in response["columns"]]
        # A List of objects. each object contain field needed information like verbose name , if summable and hints about the data type.
        "metadata": {},  # Contains information about the report as whole if it's time series or a a crosstab
        # And what's the actual and verbose names of the time series or crosstab specific columns.
        "chart_settings": [],  # a list of objects  mirror of the set charts_settings
    }


