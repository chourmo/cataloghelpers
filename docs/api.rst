API reference
=============

.. currentmodule:: cataloghelpers

Catalog
-------

.. autoclass:: Catalog
   :members:

.. autofunction:: config_path

``ROOT_VARIABLE`` is ``"CATALOGHELPERS_ROOT"``, the environment variable read
by :meth:`Catalog.default`.

Datasets
--------

.. autoclass:: Dataset
   :members:

.. autoclass:: Category
   :members:

.. autofunction:: is_edition_name

Views and export
----------------

See :meth:`Dataset.select`, :meth:`Catalog.zone` and
:meth:`Catalog.export_geopackage`.

.. autoclass:: View
   :members: read

.. autoclass:: Zone
   :members:

Geometry settings
-----------------

The CRS and precision expected of the geometries, from ``catalog.yaml`` and the
``metadata.yaml`` of the datasets: see :meth:`Catalog.geometry` and
:meth:`Dataset.geometry`.

.. autoclass:: GeometrySettings

Snapshots
---------

.. autoclass:: Snapshot
   :members:

Identifiers
-----------

``REFERENCE_TYPES`` maps the types of identifiers whose format is checked to
their :class:`~cataloghelpers.references.ReferenceType`; any other type is known when
a dataset defines it.

.. autoclass:: cataloghelpers.references.ReferenceType

Checks
------

.. autoclass:: Issue

``RULES`` maps the rules of :meth:`Catalog.check` and :meth:`Dataset.check`
to their description:

.. list-table::
   :header-rows: 1

   * - Rule
     - Problem
   * - ``loose-file``
     - file directly in a category folder, outside a dataset folder
   * - ``data-format``
     - format not allowed in Data (only Parquet and COG)
   * - ``unwanted-file``
     - notebook or temporary file
   * - ``name``
     - space or version number in a dataset or Data file name
   * - ``edition-name``
     - Sources edition folder not named by an ISO date
   * - ``partition``
     - Data folder that is not a consistent Hive partition
   * - ``empty``
     - dataset without files
   * - ``schema``
     - Parquet file whose schema differs from the dataset's first file
   * - ``unreadable``
     - Parquet file whose schema cannot be read
   * - ``manifest``
     - invalid manifest, or two snapshots with the same number
   * - ``schema-change``
     - columns removed or retyped since the last snapshot
   * - ``provenance``
     - Parquet file with an invalid or older provenance block
   * - ``geoparquet``
     - Parquet file with a WKB geometry column but no GeoParquet metadata
   * - ``metadata-missing``
     - dataset folder without metadata.yaml
   * - ``metadata``
     - invalid metadata.yaml, or a reference to a missing dataset or file
   * - ``retention``
     - retention in a Data dataset, or without a download configuration
   * - ``purgeable``
     - Sources edition beyond the retention, to delete with ``purge()``
   * - ``partitioning``
     - declared partitioning absent from the folders or not matching the values of the files
   * - ``columns``
     - documented column absent from the files, or columns without documentation in a partly documented dataset
   * - ``references``
     - column of identifiers of an unknown type, not checked by a snapshot, or whose values are not those declared
   * - ``styles``
     - declared QGIS style without file, or using a column absent from the files
   * - ``settings``
     - invalid catalog.yaml
   * - ``crs``
     - geometries of a Data dataset in another CRS than the expected one
   * - ``precision``
     - coordinates of a Data dataset finer than the expected precision

Errors
------

.. autoexception:: NotFoundError

.. autoexception:: MetadataError

.. autoexception:: SchemaChangeError

.. autoexception:: ReferenceCheckError
