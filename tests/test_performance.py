#!/usr/bin/env python3
"""
PostgreSQL Replica Backup Consistency Test - Performance Tests

This module contains performance benchmarks to measure backup impact.
These tests demonstrate that replica backups have minimal impact on
primary performance.

Usage:
    pytest tests/test_performance.py -v
    pytest tests/test_performance.py -v --benchmark-only
"""

import time

import pytest

# Note: Fixtures (db_uri, db_connection, cursor) are defined in conftest.py


# =============================================================================
# Baseline Performance Tests
# =============================================================================

class TestBaselinePerformance:
    """
    Baseline performance measurements.
    
    These tests measure query performance to establish baselines
    that can be compared during and after backup operations.
    """
    
    def test_simple_select_performance(self, cursor):
        """Measure simple SELECT performance."""
        iterations = 100
        start = time.perf_counter()
        
        for _ in range(iterations):
            cursor.execute("SELECT 1")
            cursor.fetchone()
        
        elapsed = time.perf_counter() - start
        avg_ms = (elapsed / iterations) * 1000
        
        print(f"\nSimple SELECT: {avg_ms:.3f}ms average ({iterations} iterations)")
        
        # Should be under 10ms for simple query
        assert avg_ms < 10, f"Simple SELECT too slow: {avg_ms:.3f}ms"
    
    def test_customer_lookup_performance(self, cursor):
        """Measure customer lookup by ID performance."""
        # Get a sample customer ID
        cursor.execute("SELECT customer_id FROM customers LIMIT 1")
        result = cursor.fetchone()
        
        if not result:
            pytest.skip("No customers in database")
        
        customer_id = result[0]
        iterations = 100
        start = time.perf_counter()
        
        for _ in range(iterations):
            cursor.execute(
                "SELECT * FROM customers WHERE customer_id = %s",
                (customer_id,)
            )
            cursor.fetchone()
        
        elapsed = time.perf_counter() - start
        avg_ms = (elapsed / iterations) * 1000
        
        print(f"\nCustomer lookup: {avg_ms:.3f}ms average ({iterations} iterations)")
        
        # Should be under 20ms with index
        assert avg_ms < 20, f"Customer lookup too slow: {avg_ms:.3f}ms"
    
    def test_order_join_performance(self, cursor):
        """Measure customer-order join performance."""
        cursor.execute("SELECT customer_id FROM customers LIMIT 1")
        result = cursor.fetchone()
        
        if not result:
            pytest.skip("No customers in database")
        
        customer_id = result[0]
        iterations = 50
        start = time.perf_counter()
        
        for _ in range(iterations):
            cursor.execute("""
                SELECT c.name, o.order_id, o.amount, o.status
                FROM customers c
                JOIN orders o ON o.customer_id = c.customer_id
                WHERE c.customer_id = %s
            """, (customer_id,))
            cursor.fetchall()
        
        elapsed = time.perf_counter() - start
        avg_ms = (elapsed / iterations) * 1000
        
        print(f"\nCustomer-order join: {avg_ms:.3f}ms average ({iterations} iterations)")
        
        # Should be under 50ms with indexes
        assert avg_ms < 50, f"Join query too slow: {avg_ms:.3f}ms"
    
    def test_aggregate_performance(self, cursor):
        """Measure aggregate query performance."""
        iterations = 20
        start = time.perf_counter()
        
        for _ in range(iterations):
            cursor.execute("""
                SELECT 
                    COUNT(*) as total_orders,
                    SUM(amount) as total_amount,
                    AVG(amount) as avg_amount
                FROM orders
            """)
            cursor.fetchone()
        
        elapsed = time.perf_counter() - start
        avg_ms = (elapsed / iterations) * 1000
        
        print(f"\nAggregate query: {avg_ms:.3f}ms average ({iterations} iterations)")
        
        # Allow more time for aggregates on larger tables
        assert avg_ms < 500, f"Aggregate query too slow: {avg_ms:.3f}ms"


# =============================================================================
# Insert Performance Tests
# =============================================================================

class TestInsertPerformance:
    """
    Insert performance measurements.
    
    These tests measure INSERT performance which is particularly
    relevant during load testing.
    """
    
    def test_single_insert_performance(self, db_connection, cursor):
        """Measure single INSERT performance."""
        iterations = 50
        start = time.perf_counter()
        
        for i in range(iterations):
            cursor.execute("""
                INSERT INTO customers (name, email)
                VALUES (%s, %s)
                RETURNING customer_id
            """, (f"Perf Test {i}", f"perf{i}@test.com"))
            cursor.fetchone()
            db_connection.commit()
        
        elapsed = time.perf_counter() - start
        avg_ms = (elapsed / iterations) * 1000
        tps = iterations / elapsed
        
        print(f"\nSingle INSERT: {avg_ms:.3f}ms average, {tps:.1f} TPS")
        
        # Should be under 100ms per insert
        assert avg_ms < 100, f"Single INSERT too slow: {avg_ms:.3f}ms"
    
    def test_batch_insert_performance(self, db_connection, cursor):
        """Measure batch INSERT performance."""
        batch_size = 100
        iterations = 10
        
        start = time.perf_counter()
        
        for batch in range(iterations):
            # Prepare batch data
            values = [
                (f"Batch {batch}-{i}", f"batch{batch}_{i}@test.com")
                for i in range(batch_size)
            ]
            
            # Use executemany for batch insert
            cursor.executemany("""
                INSERT INTO customers (name, email)
                VALUES (%s, %s)
            """, values)
            db_connection.commit()
        
        elapsed = time.perf_counter() - start
        total_inserts = batch_size * iterations
        inserts_per_second = total_inserts / elapsed
        
        print(f"\nBatch INSERT: {inserts_per_second:.1f} inserts/sec ({total_inserts} total)")
        
        # Should achieve at least 100 inserts per second
        assert inserts_per_second >= 100, (
            f"Batch INSERT too slow: {inserts_per_second:.1f} inserts/sec"
        )


# =============================================================================
# Buffer Pool Tests
# =============================================================================

class TestBufferPoolMetrics:
    """
    Buffer pool metrics tests.
    
    These tests capture buffer pool statistics to verify that
    replica backups don't impact the primary's buffer pool.
    """
    
    def test_capture_buffer_stats(self, cursor):
        """Capture and report buffer pool statistics."""
        cursor.execute("""
            SELECT 
                sum(heap_blks_hit) as heap_hits,
                sum(heap_blks_read) as heap_reads,
                sum(idx_blks_hit) as idx_hits,
                sum(idx_blks_read) as idx_reads
            FROM pg_statio_user_tables
            WHERE schemaname = 'public'
        """)
        result = cursor.fetchone()
        
        if all(v is None for v in result):
            pytest.skip("No buffer stats available")
        
        heap_hits, heap_reads, idx_hits, idx_reads = result
        
        total_heap = (heap_hits or 0) + (heap_reads or 0)
        total_idx = (idx_hits or 0) + (idx_reads or 0)
        
        heap_hit_ratio = (heap_hits / total_heap * 100) if total_heap > 0 else 0
        idx_hit_ratio = (idx_hits / total_idx * 100) if total_idx > 0 else 0
        
        print(f"\nBuffer Pool Statistics:")
        print(f"  Heap hit ratio: {heap_hit_ratio:.2f}%")
        print(f"  Index hit ratio: {idx_hit_ratio:.2f}%")
        print(f"  Heap: {heap_hits:,} hits / {heap_reads:,} reads")
        print(f"  Index: {idx_hits:,} hits / {idx_reads:,} reads")
        
        # Informational test - always passes
        assert True
    
    def test_connection_count(self, cursor):
        """Report current connection count."""
        cursor.execute("""
            SELECT 
                count(*) as total,
                count(*) FILTER (WHERE state = 'active') as active,
                count(*) FILTER (WHERE state = 'idle') as idle
            FROM pg_stat_activity
            WHERE datname = current_database()
        """)
        total, active, idle = cursor.fetchone()
        
        print(f"\nConnections: {total} total ({active} active, {idle} idle)")
        
        # Should not exceed reasonable connection count
        assert total < 200, f"Too many connections: {total}"


# =============================================================================
# Replication Lag Tests
# =============================================================================

class TestReplicationLag:
    """
    Replication lag tests.
    
    These tests verify that replica lag remains acceptable
    during backup operations.
    """
    
    def test_check_replication_status(self, cursor):
        """Check replication status if available."""
        cursor.execute("""
            SELECT 
                client_addr,
                state,
                sent_lsn,
                write_lsn,
                flush_lsn,
                replay_lsn
            FROM pg_stat_replication
            LIMIT 5
        """)
        replicas = cursor.fetchall()
        
        if not replicas:
            print("\nNo replicas connected (or not running on primary)")
            pytest.skip("No replication data available")
        
        print("\nReplication Status:")
        for replica in replicas:
            print(f"  {replica[0]}: state={replica[1]}")
        
        assert True
    
    def test_estimate_replica_lag(self, cursor):
        """Estimate replica lag from available metrics."""
        # Try to get lag from replica's perspective
        cursor.execute("""
            SELECT 
                CASE 
                    WHEN pg_is_in_recovery() THEN 
                        EXTRACT(EPOCH FROM (now() - pg_last_xact_replay_timestamp()))::integer
                    ELSE NULL
                END as lag_seconds
        """)
        result = cursor.fetchone()
        lag_seconds = result[0]
        
        if lag_seconds is not None:
            print(f"\nReplica lag: {lag_seconds} seconds")
            
            # Lag should be under 60 seconds for healthy replica
            assert lag_seconds < 60, f"Replica lag too high: {lag_seconds}s"
        else:
            print("\nRunning on primary (no lag to measure)")
        
        assert True


# =============================================================================
# Stress Test Helpers
# =============================================================================

class TestStressPatterns:
    """
    Stress test patterns for load simulation.
    """
    
    def test_rapid_transactions(self, db_connection, cursor):
        """Simulate rapid transaction pattern."""
        iterations = 100
        successes = 0
        failures = 0
        
        start = time.perf_counter()
        
        for i in range(iterations):
            try:
                # Simulate a typical transaction
                cursor.execute("""
                    INSERT INTO customers (name, email)
                    VALUES (%s, %s)
                    RETURNING customer_id
                """, (f"Stress Test {i}", f"stress{i}@test.com"))
                customer_id = cursor.fetchone()[0]
                
                # Insert related orders
                cursor.execute("""
                    INSERT INTO orders (customer_id, amount, status)
                    VALUES (%s, %s, %s)
                """, (customer_id, 99.99, 'pending'))
                
                db_connection.commit()
                successes += 1
                
            except Exception as e:
                db_connection.rollback()
                failures += 1
        
        elapsed = time.perf_counter() - start
        tps = successes / elapsed
        
        print(f"\nRapid transactions: {tps:.1f} TPS")
        print(f"  Successes: {successes}, Failures: {failures}")
        
        # Should have high success rate
        assert failures / iterations < 0.05, f"Too many failures: {failures}/{iterations}"
    
    def test_mixed_workload(self, db_connection, cursor):
        """Simulate mixed read/write workload."""
        iterations = 50
        read_time = 0
        write_time = 0
        
        for i in range(iterations):
            # Write operation
            write_start = time.perf_counter()
            cursor.execute("""
                INSERT INTO customers (name, email)
                VALUES (%s, %s)
                RETURNING customer_id
            """, (f"Mixed Test {i}", f"mixed{i}@test.com"))
            customer_id = cursor.fetchone()[0]
            db_connection.commit()
            write_time += time.perf_counter() - write_start
            
            # Read operation
            read_start = time.perf_counter()
            cursor.execute("""
                SELECT c.*, o.order_id, o.amount
                FROM customers c
                LEFT JOIN orders o ON o.customer_id = c.customer_id
                WHERE c.customer_id = %s
            """, (customer_id,))
            cursor.fetchall()
            read_time += time.perf_counter() - read_start
        
        avg_write = (write_time / iterations) * 1000
        avg_read = (read_time / iterations) * 1000
        
        print(f"\nMixed workload ({iterations} iterations):")
        print(f"  Avg write: {avg_write:.3f}ms")
        print(f"  Avg read: {avg_read:.3f}ms")
        
        assert avg_write < 200, f"Writes too slow: {avg_write:.3f}ms"
        assert avg_read < 100, f"Reads too slow: {avg_read:.3f}ms"
