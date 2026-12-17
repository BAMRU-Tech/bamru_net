"""For test classes that run outside a transaction, as TransactionTestCase and the live server's do."""
from django.db import connection


class KeepsMigrationData:
    """Keeps the rows the migrations add, such as the member statuses. Django flushes the database after each
    test of such a class."""
    serialized_rollback = True  # Puts them back before each test.

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        # The flush that ends the last test removes them too, and a database kept with --keepdb needs them.
        connection.creation.deserialize_db_from_string(connection._test_serialized_contents)
