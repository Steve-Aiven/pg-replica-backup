#!/usr/bin/env python3
"""
PostgreSQL Replica Backup Consistency Test - pytest Test Suite

This module contains pytest tests for verifying backup consistency.
These tests can be run against a restored backup or the live database.

Usage:
    pytest tests/test_consistency.py -v
    pytest tests/test_consistency.py -v --db-uri="postgresql://..."
"""

import pytest

# Note: Fixtures (db_uri, db_connection, cursor) are defined in conftest.py


# =============================================================================
# Test 1: Referential Integrity
# =============================================================================

class TestReferentialIntegrity:
    """
    Tests for referential integrity between parent and child tables.
    
    Addresses the concern: "Different tables might not be captured consistently"
    
    If pg_dump captured tables at different points, we would see
    orders referencing parent records that don't exist.
    """
    
    def test_no_orphaned_orders(self, cursor):
        """Verify all orders reference valid customers."""
        cursor.execute("""
            SELECT COUNT(*) 
            FROM orders o
            LEFT JOIN customers c ON o.customer_id = c.customer_id
            WHERE c.customer_id IS NULL
        """)
        orphaned_count = cursor.fetchone()[0]
        
        assert orphaned_count == 0, (
            f"Found {orphaned_count} orphaned orders. "
            "This indicates tables were not captured consistently."
        )
    
    def test_all_customers_have_valid_ids(self, cursor):
        """Verify all customer IDs are positive integers."""
        cursor.execute("""
            SELECT COUNT(*) FROM customers
            WHERE customer_id <= 0 OR customer_id IS NULL
        """)
        invalid_count = cursor.fetchone()[0]
        
        assert invalid_count == 0, f"Found {invalid_count} customers with invalid IDs"
    
    def test_all_orders_have_valid_customer_refs(self, cursor):
        """Verify all orders have non-null customer references."""
        cursor.execute("""
            SELECT COUNT(*) FROM orders
            WHERE customer_id IS NULL
        """)
        null_refs = cursor.fetchone()[0]
        
        assert null_refs == 0, f"Found {null_refs} orders with null customer_id"
    
    def test_customer_order_ratio_reasonable(self, cursor):
        """Verify the ratio of orders to customers is reasonable."""
        cursor.execute("SELECT COUNT(*) FROM customers")
        customer_count = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM orders")
        order_count = cursor.fetchone()[0]
        
        if customer_count > 0:
            ratio = order_count / customer_count
            # Each customer should have 3-5 orders based on our generator
            assert 1 <= ratio <= 10, (
                f"Order to customer ratio is {ratio:.2f}, "
                "expected between 1 and 10"
            )


# =============================================================================
# Test 2: Transaction Atomicity
# =============================================================================

class TestTransactionAtomicity:
    """
    Tests for transaction atomicity.
    
    Addresses the concern: "Transactions might be partially captured"
    
    Each transaction in our test logs its expected_operations count.
    If a transaction is partially captured, the actual count won't match.
    """
    
    def test_no_partial_transactions(self, cursor):
        """Verify all transactions have complete operations."""
        cursor.execute("""
            SELECT 
                transaction_id,
                MAX(expected_operations) as expected,
                COUNT(*) as actual
            FROM transaction_log
            WHERE expected_operations IS NOT NULL
            GROUP BY transaction_id
            HAVING MAX(expected_operations) != COUNT(*)
        """)
        partial_txns = cursor.fetchall()
        
        assert len(partial_txns) == 0, (
            f"Found {len(partial_txns)} partial transactions. "
            f"Examples: {partial_txns[:3]}"
        )
    
    def test_transaction_ids_not_null(self, cursor):
        """Verify all transaction_log entries have transaction IDs."""
        cursor.execute("""
            SELECT COUNT(*) FROM transaction_log
            WHERE transaction_id IS NULL
        """)
        null_txids = cursor.fetchone()[0]
        
        assert null_txids == 0, f"Found {null_txids} log entries without transaction_id"
    
    def test_operation_sequences_complete(self, cursor):
        """Verify operation sequences are complete (1 to N)."""
        cursor.execute("""
            WITH tx_sequences AS (
                SELECT 
                    transaction_id,
                    array_agg(operation_sequence ORDER BY operation_sequence) as sequences,
                    MAX(expected_operations) as expected
                FROM transaction_log
                WHERE expected_operations IS NOT NULL
                GROUP BY transaction_id
            )
            SELECT transaction_id, sequences, expected
            FROM tx_sequences
            WHERE array_length(sequences, 1) != expected
        """)
        incomplete = cursor.fetchall()
        
        assert len(incomplete) == 0, (
            f"Found {len(incomplete)} transactions with incomplete sequences"
        )


# =============================================================================
# Test 3: Transaction Ordering
# =============================================================================

class TestTransactionOrdering:
    """
    Tests for transaction ordering consistency.
    
    Verifies that transaction IDs follow expected patterns without
    unexplained gaps that would indicate inconsistent capture.
    """
    
    def test_transaction_ids_are_sequential_pattern(self, cursor):
        """Verify transaction IDs show reasonable progression."""
        cursor.execute("""
            SELECT 
                MIN(transaction_id) as min_txid,
                MAX(transaction_id) as max_txid,
                COUNT(DISTINCT transaction_id) as unique_count
            FROM transaction_log
            WHERE transaction_id IS NOT NULL
        """)
        result = cursor.fetchone()
        
        if result[0] is None:
            pytest.skip("No transaction log data")
        
        min_txid, max_txid, unique_count = result
        expected_range = max_txid - min_txid + 1
        
        # Allow some gaps (rolled back transactions) but not excessive
        gap_percentage = ((expected_range - unique_count) / expected_range * 100) if expected_range > 0 else 0
        
        assert gap_percentage <= 20, (
            f"Transaction ID gap percentage is {gap_percentage:.1f}%, "
            f"which may indicate inconsistent capture"
        )
    
    def test_transaction_ids_positive(self, cursor):
        """Verify all transaction IDs are positive."""
        cursor.execute("""
            SELECT COUNT(*) FROM transaction_log
            WHERE transaction_id <= 0
        """)
        invalid = cursor.fetchone()[0]
        
        assert invalid == 0, f"Found {invalid} non-positive transaction IDs"


# =============================================================================
# Test 4: Timestamp Consistency
# =============================================================================

class TestTimestampConsistency:
    """
    Tests for timestamp consistency within the backup.
    
    A consistent backup should have timestamps that make sense
    relative to each other and to the backup time.
    """
    
    def test_all_timestamps_valid(self, cursor):
        """Verify all timestamps are valid (not null, not in future)."""
        cursor.execute("""
            SELECT COUNT(*) FROM customers
            WHERE created_at IS NULL OR created_at > NOW()
        """)
        invalid_customer_timestamps = cursor.fetchone()[0]
        
        cursor.execute("""
            SELECT COUNT(*) FROM orders
            WHERE created_at IS NULL OR created_at > NOW()
        """)
        invalid_order_timestamps = cursor.fetchone()[0]
        
        total_invalid = invalid_customer_timestamps + invalid_order_timestamps
        assert total_invalid == 0, f"Found {total_invalid} invalid timestamps"
    
    def test_order_timestamps_after_customer_timestamps(self, cursor):
        """Verify orders are created at or after their customer."""
        cursor.execute("""
            SELECT COUNT(*)
            FROM orders o
            JOIN customers c ON o.customer_id = c.customer_id
            WHERE o.created_at < c.created_at
        """)
        invalid = cursor.fetchone()[0]
        
        assert invalid == 0, (
            f"Found {invalid} orders created before their customer"
        )
    
    def test_transaction_log_timestamps_ordered(self, cursor):
        """Verify transaction log timestamps are roughly ordered."""
        cursor.execute("""
            SELECT COUNT(*)
            FROM transaction_log t1
            JOIN transaction_log t2 ON t1.transaction_id = t2.transaction_id
            WHERE t1.operation_sequence < t2.operation_sequence
            AND t1.timestamp > t2.timestamp + INTERVAL '1 second'
        """)
        out_of_order = cursor.fetchone()[0]
        
        # Allow some tolerance for same-second operations
        assert out_of_order == 0, (
            f"Found {out_of_order} operations with out-of-order timestamps"
        )


# =============================================================================
# Test 5: Business Logic Consistency
# =============================================================================

class TestBusinessLogic:
    """
    Tests for business logic consistency.
    
    Verifies that the data follows expected business rules.
    """
    
    def test_order_amounts_positive(self, cursor):
        """Verify all order amounts are positive."""
        cursor.execute("""
            SELECT COUNT(*) FROM orders WHERE amount < 0
        """)
        negative = cursor.fetchone()[0]
        
        assert negative == 0, f"Found {negative} orders with negative amounts"
    
    def test_order_statuses_valid(self, cursor):
        """Verify all order statuses are valid."""
        valid_statuses = ['pending', 'processing', 'shipped', 'delivered', 'cancelled']
        
        cursor.execute(f"""
            SELECT COUNT(*) FROM orders
            WHERE status NOT IN %s
        """, (tuple(valid_statuses),))
        invalid = cursor.fetchone()[0]
        
        assert invalid == 0, f"Found {invalid} orders with invalid status"
    
    def test_customer_names_not_empty(self, cursor):
        """Verify all customers have names."""
        cursor.execute("""
            SELECT COUNT(*) FROM customers
            WHERE name IS NULL OR TRIM(name) = ''
        """)
        empty_names = cursor.fetchone()[0]
        
        assert empty_names == 0, f"Found {empty_names} customers with empty names"
    
    def test_orders_per_customer_in_range(self, cursor):
        """Verify orders per customer is in expected range."""
        cursor.execute("""
            SELECT 
                MIN(order_count) as min_orders,
                MAX(order_count) as max_orders,
                AVG(order_count) as avg_orders
            FROM (
                SELECT customer_id, COUNT(*) as order_count
                FROM orders
                GROUP BY customer_id
            ) as counts
        """)
        result = cursor.fetchone()
        
        if result[0] is None:
            pytest.skip("No orders in database")
        
        min_orders, max_orders, avg_orders = result
        
        # Based on our generator: 3-5 orders per customer
        assert min_orders >= 1, f"Found customer with only {min_orders} orders"
        assert max_orders <= 20, f"Found customer with {max_orders} orders (suspiciously high)"


# =============================================================================
# Integration Tests
# =============================================================================

class TestDataIntegrity:
    """
    Integration tests that verify overall data integrity.
    """
    
    def test_transaction_log_matches_tables(self, cursor):
        """Verify transaction log entries match actual table records."""
        # Check customer inserts
        cursor.execute("""
            SELECT COUNT(*) FROM transaction_log
            WHERE table_name = 'customers' AND operation = 'INSERT'
        """)
        logged_customers = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM customers")
        actual_customers = cursor.fetchone()[0]
        
        # Allow for test data that might not be logged
        if logged_customers > 0:
            ratio = actual_customers / logged_customers if logged_customers > 0 else 0
            assert 0.9 <= ratio <= 1.1, (
                f"Customer count mismatch: {actual_customers} actual vs "
                f"{logged_customers} logged"
            )
    
    def test_no_dangling_references(self, cursor):
        """Verify there are no dangling foreign key references."""
        # This should never happen if FK constraints are enabled
        cursor.execute("""
            SELECT 
                'orders->customers' as relationship,
                COUNT(*) as dangling
            FROM orders o
            LEFT JOIN customers c ON o.customer_id = c.customer_id
            WHERE c.customer_id IS NULL
        """)
        dangling = cursor.fetchone()[1]
        
        assert dangling == 0, "Found dangling foreign key references"


# =============================================================================
# Performance Tests (Informational)
# =============================================================================

class TestPerformanceMetrics:
    """
    Collect performance metrics (informational, not assertions).
    """
    
    def test_table_sizes(self, cursor):
        """Report table sizes for reference."""
        cursor.execute("""
            SELECT 
                relname as table_name,
                n_live_tup as row_count
            FROM pg_stat_user_tables
            WHERE schemaname = 'public'
            ORDER BY n_live_tup DESC
        """)
        sizes = cursor.fetchall()
        
        print("\nTable sizes:")
        for table, count in sizes:
            print(f"  {table}: {count:,} rows")
        
        # This test always passes, just reports info
        assert True
    
    def test_index_usage(self, cursor):
        """Report index usage for reference."""
        cursor.execute("""
            SELECT 
                indexrelname as index_name,
                idx_scan as scans,
                idx_tup_read as tuples_read
            FROM pg_stat_user_indexes
            WHERE schemaname = 'public'
            ORDER BY idx_scan DESC
            LIMIT 10
        """)
        indexes = cursor.fetchall()
        
        print("\nIndex usage:")
        for name, scans, tuples in indexes:
            print(f"  {name}: {scans:,} scans, {tuples:,} tuples read")
        
        assert True
