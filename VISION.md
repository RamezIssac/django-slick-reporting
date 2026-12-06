# Vision

`django-slick-reporting` exists so that whenever there is data to compute and display, in a table or a chart, slick reporting is the place to go.
It is a reporting engine with batteries included: it computes the numbers, and it ships what it takes to show them.
It serves two kinds of users on equal footing: the developer who has data and questions to answer from it, and the libraries built on it.
A change that a library built on slick reporting asks for is taken only when it also serves a developer who uses slick reporting directly.
It owns exactly one thing: the path from data to correct numbers in a table or a chart.

## Data comes first

Data is the starting point, and the framework around the engine is only the way it reaches that data.
Django and its ORM are the ecosystem slick reporting runs in today, and the direction is to support broader systems beyond them.
A report goes to the data where it already sits, and the data does not have to be reshaped for the report first.
Data that something upstream already computed is taken as it stands and is not computed a second time.
A change that lets the engine compute over data it could not reach before belongs here.

## A report is a declaration

A common report on a transaction model, from computation to table to chart, needs nothing more than a declaration.
The developer states what to compute and can also state how to compute it, and the engine is tuned to be very effective for these reports.
Reading a report's declaration tells the reader what the report shows.
The common case stays short, and a richer report is the same declaration saying more.
Where a declaration cannot say what a project needs, the library offers a way to extend it, and the declaration stays the common path.

## One engine behind every surface

There is one computation engine, and every surface that shows a number goes through it.
The engine is a library in its own right: code can ask it for computed results and serve them any way it wants.
A number shown on a page, in a widget, in an export or in an answer is computed once, by the same code.
When two code paths compute the same number, the work is to fold them back into one.

## The numbers are right

A wrong total is the worst defect a reporting library can ship, and fixing one outranks any feature.
The engine aggregates wherever it is most practical and efficient, in the database or in Python, in line with every other principle here.
Cost is always on guard and kept to a minimum, in the database and in the engine's own Python, and a change that makes a report quietly more expensive is a regression.
A value in the data is shown as text on the report page and never runs as code.

## Tables and charts are wrappers

A report works on install, with a page, a table and a chart to show it.
The bundled front end stays the default, and every part of it can be overridden.
Tables and charts are thin wrappers over tools a project already uses, and each of them can be swapped for another.
Any other table or chart engine plugs in through the same entry as the ones that ship.
What a report returns is a documented contract, and any front end can read it directly.
The bundled front end is one choice among many, and the library's commitment is to the declaration, the engine and the response it returns.

## Accounting is native

The library was carved out of an ERP framework and keeps that framework's sense of financial reporting.
Debit and credit, balances, quantities, and documents that add or subtract ship as ready calculations: a project uses them without needing to write them itself, and it can write its own when it needs to.
The library stays complete on its own: a project with no ERP installs it and gets every kind of report.

## An answer carries its report

A question asked in plain language is answered with the report that backs it.
A language model plans the report, the engine computes it, and every number in the answer comes from the engine.
An answer shows the report it was computed from, and the reader can check one against the other.
The language model is the project's choice, and small and local models are first-class.

## Change is promised by the version number

A breaking change ships only in a major release.
Before a public name or a response shape breaks, it is generally deprecated with a warning for one release first.
Every release lists what was added, fixed, deprecated, broken and removed, and a breaking change carries the way to migrate.
While slick reporting runs on Django, the Python and Django versions it supports follow Django's own supported versions.

## Scope

Slick reporting is for any data a project wants computed and displayed, in a table or a chart.
It is a library a project installs, not a hosted service, and it reports on data the project already has.
Reports read data and leave it unchanged.
It holds no business domain of its own: the business models belong to the project or to the libraries built on it.
Access belongs to the host project, and every surface, the assistant included, passes through the project's own check.
Data reaches a language model only through a backend the project configures.
A heavy capability a project can add on its own stays out of the core, and the documentation shows how to add it.
The direction is more inclusiveness: more places the data can sit, more tables, chart engines and front ends that show it, and a runtime beyond Django.

A change aligns when it lets the one engine take data from a new place or serve it to a new table, chart or consumer, makes the numbers more trustworthy or cheaper to compute, keeps a report a short declaration, makes the accounting calculations more complete, or helps a library built on it in a way that also makes sense standalone.
A change should be resisted when it adds a second path that computes the same number, aggregates in the database or in Python where the other would be more practical, lengthens the declaration for the common case, breaks a public name or a response shape outside a major release, or ties the library to one front end, one chart engine, or one model provider.
