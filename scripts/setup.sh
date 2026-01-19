#!/usr/bin/env bash
# =============================================================================
# PostgreSQL Replica Backup Consistency Test - Database Setup Script
# =============================================================================
# This script creates the test schema with:
# - customers table (parent)
# - orders table (child with FK to customers)
# - transaction_log table (for tracking transaction boundaries)
#
# The schema is designed to detect consistency violations in backups:
# - Referential integrity between customers and orders
# - Transaction atomicity via transaction_log
# - Timestamp ordering for point-in-time verification
# =============================================================================

set -euo pipefail

# =============================================================================
# Configuration
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

# =============================================================================
# Functions
# =============================================================================

log_info() {
    echo -e "${BLUE}[INFO]${NC} $(date '+%Y-%m-%d %H:%M:%S') - $1"
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $(date '+%Y-%m-%d %H:%M:%S') - $1"
}

log_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $(date '+%Y-%m-%d %H:%M:%S') - $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $(date '+%Y-%m-%d %H:%M:%S') - $1"
}

# =============================================================================
# Load Environment
# =============================================================================

# Try to load from generated env file first, then .env
if [[ -f "${PROJECT_DIR}/.env.generated" ]]; then
    log_info "Loading environment from .env.generated"
    source "${PROJECT_DIR}/.env.generated"
elif [[ -f "${PROJECT_DIR}/.env" ]]; then
    log_info "Loading environment from .env"
    source "${PROJECT_DIR}/.env"
else
    log_error "No environment file found. Run terraform apply first or create .env"
    exit 1
fi

# Validate required variables
if [[ -z "${PRIMARY_URI:-}" ]] && [[ -z "${PRIMARY_HOST:-}" ]]; then
    log_error "PRIMARY_URI or PRIMARY_HOST must be set"
    exit 1
fi

# Build connection string if not using URI
if [[ -n "${PRIMARY_URI:-}" ]]; then
    CONN_STRING="${PRIMARY_URI}"
else
    CONN_STRING="postgresql://${PRIMARY_USER}:${PRIMARY_PASSWORD}@${PRIMARY_HOST}:${PRIMARY_PORT}/${PRIMARY_DATABASE}?sslmode=require"
fi

# =============================================================================
# Schema Definition
# =============================================================================

read -r -d '' SCHEMA_SQL << 'EOF' || true
-- =============================================================================
-- PostgreSQL Replica Backup Consistency Test Schema
-- =============================================================================
-- This schema is designed to detect backup consistency issues by:
-- 1. Using foreign keys to verify referential integrity
-- 2. Logging transaction IDs to verify atomicity
-- 3. Using timestamps to verify point-in-time consistency
-- =============================================================================

-- Drop existing tables if they exist (for clean restart)
DROP TABLE IF EXISTS transaction_log CASCADE;
DROP TABLE IF EXISTS orders CASCADE;
DROP TABLE IF EXISTS customers CASCADE;
DROP TABLE IF EXISTS backup_metadata CASCADE;

-- =============================================================================
-- Customers Table (Parent)
-- =============================================================================
-- Primary entity that orders reference. If a backup captures an order
-- without its customer, we have a consistency violation.

CREATE TABLE customers (
    customer_id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    
    -- Transaction tracking for consistency verification
    txid BIGINT DEFAULT txid_current(),
    
    -- Constraints for data validation
    CONSTRAINT customers_name_not_empty CHECK (LENGTH(TRIM(name)) > 0)
);

-- Index for performance during verification
CREATE INDEX idx_customers_txid ON customers(txid);
CREATE INDEX idx_customers_created_at ON customers(created_at);

COMMENT ON TABLE customers IS 'Parent table for consistency testing - orders must reference valid customers';
COMMENT ON COLUMN customers.txid IS 'Transaction ID when row was inserted - used to verify transaction atomicity';

-- =============================================================================
-- Orders Table (Child with Foreign Key)
-- =============================================================================
-- Child table that MUST reference a valid customer. If backup captures
-- orders without their parent customers, FK validation fails.

CREATE TABLE orders (
    order_id SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id) ON DELETE RESTRICT,
    amount DECIMAL(10,2) NOT NULL CHECK (amount >= 0),
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    
    -- Transaction tracking for consistency verification
    txid BIGINT DEFAULT txid_current(),
    
    -- Status must be one of valid values
    CONSTRAINT orders_valid_status CHECK (
        status IN ('pending', 'processing', 'shipped', 'delivered', 'cancelled')
    )
);

-- Indexes for performance
CREATE INDEX idx_orders_customer_id ON orders(customer_id);
CREATE INDEX idx_orders_txid ON orders(txid);
CREATE INDEX idx_orders_created_at ON orders(created_at);
CREATE INDEX idx_orders_status ON orders(status);

COMMENT ON TABLE orders IS 'Child table with FK to customers - used to verify referential integrity in backups';
COMMENT ON COLUMN orders.txid IS 'Transaction ID when row was inserted - must match customer txid for same transaction';

-- =============================================================================
-- Transaction Log Table
-- =============================================================================
-- Audit table that records each operation within a transaction.
-- Used to verify that transactions are atomic - all operations or none.

CREATE TABLE transaction_log (
    log_id SERIAL PRIMARY KEY,
    transaction_id BIGINT NOT NULL DEFAULT txid_current(),
    operation TEXT NOT NULL,
    table_name TEXT NOT NULL,
    record_id INTEGER NOT NULL,
    expected_operations INTEGER, -- How many ops this txn should have
    operation_sequence INTEGER,  -- Which op number this is (1 of N)
    timestamp TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    
    -- Metadata for verification
    committed BOOLEAN DEFAULT FALSE
);

-- Indexes for efficient querying
CREATE INDEX idx_transaction_log_txid ON transaction_log(transaction_id);
CREATE INDEX idx_transaction_log_timestamp ON transaction_log(timestamp);
CREATE INDEX idx_transaction_log_table_name ON transaction_log(table_name);

COMMENT ON TABLE transaction_log IS 'Audit log to verify transaction atomicity - partial transactions indicate consistency issues';
COMMENT ON COLUMN transaction_log.expected_operations IS 'Total operations expected in this transaction';
COMMENT ON COLUMN transaction_log.operation_sequence IS 'Sequence number of this operation within the transaction';

-- =============================================================================
-- Backup Metadata Table
-- =============================================================================
-- Records backup attempts for reference during verification

CREATE TABLE backup_metadata (
    backup_id SERIAL PRIMARY KEY,
    backup_start_time TIMESTAMP WITH TIME ZONE NOT NULL,
    backup_end_time TIMESTAMP WITH TIME ZONE,
    backup_type TEXT NOT NULL, -- 'replica' or 'primary'
    backup_source TEXT NOT NULL, -- 'replica' or 'primary'
    start_lsn TEXT,
    end_lsn TEXT,
    replica_lag_ms INTEGER,
    file_path TEXT,
    file_size_bytes BIGINT,
    status TEXT DEFAULT 'in_progress',
    notes TEXT
);

COMMENT ON TABLE backup_metadata IS 'Tracks backup operations for reference during consistency verification';

-- =============================================================================
-- Helper Functions
-- =============================================================================

-- Function to get current replica lag (for monitoring)
CREATE OR REPLACE FUNCTION get_replica_lag_ms()
RETURNS BIGINT AS $$
DECLARE
    lag_interval INTERVAL;
    lag_ms BIGINT;
BEGIN
    -- This will return NULL on primary, value on replica
    SELECT replay_lag INTO lag_interval
    FROM pg_stat_replication
    LIMIT 1;
    
    IF lag_interval IS NULL THEN
        -- Try from replica's perspective
        SELECT EXTRACT(EPOCH FROM (now() - pg_last_xact_replay_timestamp())) * 1000 
        INTO lag_ms;
        RETURN COALESCE(lag_ms, 0);
    END IF;
    
    RETURN EXTRACT(EPOCH FROM lag_interval) * 1000;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION get_replica_lag_ms() IS 'Returns current replica lag in milliseconds';

-- Function to verify transaction atomicity
CREATE OR REPLACE FUNCTION verify_transaction_atomicity()
RETURNS TABLE (
    transaction_id BIGINT,
    expected_ops INTEGER,
    actual_ops BIGINT,
    is_complete BOOLEAN
) AS $$
BEGIN
    RETURN QUERY
    SELECT 
        tl.transaction_id,
        MAX(tl.expected_operations)::INTEGER as expected_ops,
        COUNT(*)::BIGINT as actual_ops,
        (COUNT(*) = MAX(tl.expected_operations)) as is_complete
    FROM transaction_log tl
    GROUP BY tl.transaction_id
    HAVING MAX(tl.expected_operations) IS NOT NULL;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION verify_transaction_atomicity() IS 'Checks that all transactions have expected number of operations';

-- Function to check referential integrity
CREATE OR REPLACE FUNCTION check_referential_integrity()
RETURNS TABLE (
    orphaned_orders BIGINT,
    total_orders BIGINT,
    total_customers BIGINT,
    is_valid BOOLEAN
) AS $$
BEGIN
    RETURN QUERY
    SELECT 
        (SELECT COUNT(*) FROM orders o 
         LEFT JOIN customers c ON o.customer_id = c.customer_id 
         WHERE c.customer_id IS NULL)::BIGINT as orphaned_orders,
        (SELECT COUNT(*) FROM orders)::BIGINT as total_orders,
        (SELECT COUNT(*) FROM customers)::BIGINT as total_customers,
        (SELECT COUNT(*) FROM orders o 
         LEFT JOIN customers c ON o.customer_id = c.customer_id 
         WHERE c.customer_id IS NULL) = 0 as is_valid;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION check_referential_integrity() IS 'Verifies all orders reference valid customers';

-- =============================================================================
-- Grant Permissions
-- =============================================================================

-- Grant permissions to test user if exists
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'test_user') THEN
        GRANT ALL ON ALL TABLES IN SCHEMA public TO test_user;
        GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO test_user;
        GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO test_user;
    END IF;
END;
$$;

-- =============================================================================
-- Verification
-- =============================================================================

-- Insert a test record to verify schema
INSERT INTO customers (name, email) VALUES ('Test Customer', 'test@example.com');
INSERT INTO orders (customer_id, amount, status) VALUES (1, 99.99, 'pending');
INSERT INTO transaction_log (operation, table_name, record_id, expected_operations, operation_sequence)
VALUES ('INSERT', 'customers', 1, 2, 1), ('INSERT', 'orders', 1, 2, 2);

-- Verify the test data
DO $$
DECLARE
    customer_count INTEGER;
    order_count INTEGER;
    log_count INTEGER;
BEGIN
    SELECT COUNT(*) INTO customer_count FROM customers;
    SELECT COUNT(*) INTO order_count FROM orders;
    SELECT COUNT(*) INTO log_count FROM transaction_log;
    
    IF customer_count > 0 AND order_count > 0 AND log_count > 0 THEN
        RAISE NOTICE 'Schema verification successful: % customers, % orders, % log entries', 
            customer_count, order_count, log_count;
    ELSE
        RAISE EXCEPTION 'Schema verification failed';
    END IF;
END;
$$;

-- Clean up test data for fresh start
TRUNCATE customers, orders, transaction_log RESTART IDENTITY CASCADE;

EOF

# =============================================================================
# Main Execution
# =============================================================================

echo ""
echo -e "${CYAN}╔══════════════════════════════════════════════════════════════════════════════╗${NC}"
echo -e "${CYAN}║     PostgreSQL Replica Backup Consistency Test - Database Setup              ║${NC}"
echo -e "${CYAN}╚══════════════════════════════════════════════════════════════════════════════╝${NC}"
echo ""

log_info "Connecting to PostgreSQL..."
log_info "Host: ${PRIMARY_HOST:-'from URI'}"

# Execute schema
log_info "Creating test schema..."

if psql "${CONN_STRING}" -v ON_ERROR_STOP=1 <<< "${SCHEMA_SQL}"; then
    log_success "Schema created successfully!"
else
    log_error "Failed to create schema"
    exit 1
fi

# Verify tables exist
log_info "Verifying schema..."

TABLE_CHECK=$(psql "${CONN_STRING}" -t -c "
SELECT COUNT(*) FROM information_schema.tables 
WHERE table_schema = 'public' 
AND table_name IN ('customers', 'orders', 'transaction_log', 'backup_metadata');
")

if [[ "${TABLE_CHECK// /}" == "4" ]]; then
    log_success "All tables created successfully!"
else
    log_error "Expected 4 tables, found ${TABLE_CHECK// /}"
    exit 1
fi

# Show table info
echo ""
log_info "Created tables:"
psql "${CONN_STRING}" -c "
SELECT 
    table_name,
    (SELECT COUNT(*) FROM information_schema.columns c WHERE c.table_name = t.table_name) as columns
FROM information_schema.tables t
WHERE table_schema = 'public' 
AND table_type = 'BASE TABLE'
ORDER BY table_name;
"

echo ""
log_success "Database setup complete!"
echo ""
echo -e "${GREEN}Next steps:${NC}"
echo "  1. Run load generator:   python scripts/generate_load.py"
echo "  2. Take replica backup:  ./scripts/backup_from_replica.sh"
echo "  3. Verify consistency:   python scripts/verify_consistency.py"
echo ""
