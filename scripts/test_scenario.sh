#!/usr/bin/env bash
# =============================================================================
# PostgreSQL Replica Backup Consistency Test - Main Test Orchestration
# =============================================================================
# This script orchestrates the complete test scenario:
# 1. Deploy infrastructure with Terraform (optional)
# 2. Create database schema
# 3. Start load generation in background
# 4. Wait for transactions to build up
# 5. Take backup from replica during active load
# 6. Continue load for additional time
# 7. Stop load generation
# 8. Verify backup consistency
# 9. Generate comprehensive report
#
# This proves replica-based backups maintain full consistency.
# =============================================================================

set -euo pipefail

# =============================================================================
# Configuration
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
RESULTS_DIR="${PROJECT_DIR}/results"
TERRAFORM_DIR="${PROJECT_DIR}/terraform"

# Test parameters (can be overridden via environment)
LOAD_DURATION_BEFORE="${LOAD_DURATION_BEFORE:-30}"  # Seconds before backup
LOAD_DURATION_AFTER="${LOAD_DURATION_AFTER:-10}"    # Seconds after backup
TRANSACTION_COUNT="${TRANSACTION_COUNT:-400}"       # Number of transactions
CONCURRENT_WORKERS="${CONCURRENT_WORKERS:-40}"      # Parallel workers
TX_DELAY_MIN="${TX_DELAY_MIN:-0.0}"                 # Min delay between txns
TX_DELAY_MAX="${TX_DELAY_MAX:-0.0}"                 # Max delay between txns
RUN_PRIMARY_BACKUP="${RUN_PRIMARY_BACKUP:-true}"    # Run primary backup test
SKIP_TERRAFORM="${SKIP_TERRAFORM:-false}"           # Skip terraform apply
SKIP_CLEANUP="${SKIP_CLEANUP:-false}"               # Skip cleanup at end

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
MAGENTA='\033[0;35m'
BOLD='\033[1m'
NC='\033[0m' # No Color

# Timing
START_TIME=$(date +%s)

# =============================================================================
# Functions
# =============================================================================

log_step() {
    local step_num=$1
    local step_desc=$2
    echo ""
    echo -e "${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "${CYAN}  Step ${step_num}: ${step_desc}${NC}"
    echo -e "${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo ""
}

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

# Cleanup function
cleanup() {
    log_info "Cleaning up..."
    
    # Kill background load generator if running
    if [[ -n "${LOAD_PID:-}" ]] && kill -0 "${LOAD_PID}" 2>/dev/null; then
        log_info "Stopping load generator (PID: ${LOAD_PID})..."
        kill "${LOAD_PID}" 2>/dev/null || true
        wait "${LOAD_PID}" 2>/dev/null || true
    fi
    
    log_info "Cleanup complete"
}

# Set trap for cleanup
trap cleanup EXIT

# Progress countdown
countdown() {
    local seconds=$1
    local message=${2:-"Waiting"}
    
    for ((i=seconds; i>0; i--)); do
        printf "\r${BLUE}[INFO]${NC} ${message}: ${CYAN}%02d${NC} seconds remaining..." "$i"
        sleep 1
    done
    printf "\r${BLUE}[INFO]${NC} ${message}: ${GREEN}Done!${NC}                           \n"
}

# =============================================================================
# Prerequisites Check
# =============================================================================

check_prerequisites() {
    local missing=()
    
    command -v psql >/dev/null 2>&1 || missing+=("psql")
    command -v pg_dump >/dev/null 2>&1 || missing+=("pg_dump")
    command -v python3 >/dev/null 2>&1 || missing+=("python3")
    command -v terraform >/dev/null 2>&1 || missing+=("terraform")
    
    if [[ ${#missing[@]} -gt 0 ]]; then
        log_error "Missing required tools: ${missing[*]}"
        echo "Please install the missing tools and try again."
        exit 1
    fi
    
    # Check for Python dependencies
    if ! python3 -c "import psycopg2" 2>/dev/null; then
        log_warning "Python dependencies not found"
        echo ""
        echo "Please install Python dependencies:"
        echo "  python3 -m venv venv"
        echo "  source venv/bin/activate"
        echo "  pip install -r requirements.txt"
        echo ""
        echo "Or if you prefer system-wide installation:"
        echo "  pip3 install --user -r requirements.txt"
        exit 1
    fi
    
    log_success "All prerequisites met"
}

# Activate virtual environment if it exists
activate_venv() {
    if [[ -f "${PROJECT_DIR}/venv/bin/activate" ]]; then
        log_info "Activating virtual environment..."
        source "${PROJECT_DIR}/venv/bin/activate"
    elif [[ -n "${VIRTUAL_ENV:-}" ]]; then
        log_info "Using existing virtual environment: ${VIRTUAL_ENV}"
    fi
}

# =============================================================================
# Main Script
# =============================================================================

echo ""
echo -e "${CYAN}╔══════════════════════════════════════════════════════════════════════════════╗${NC}"
echo -e "${CYAN}║                                                                              ║${NC}"
echo -e "${CYAN}║       ${BOLD}PostgreSQL Replica Backup Consistency Test${NC}${CYAN}                            ║${NC}"
echo -e "${CYAN}║                                                                              ║${NC}"
echo -e "${CYAN}║       Proving replica backups maintain transactional consistency             ║${NC}"
echo -e "${CYAN}║       Verifying backup integrity and consistency                             ║${NC}"
echo -e "${CYAN}║                                                                              ║${NC}"
echo -e "${CYAN}╚══════════════════════════════════════════════════════════════════════════════╝${NC}"
echo ""

# Create results directory
mkdir -p "${RESULTS_DIR}"

# Configuration summary
echo -e "${BOLD}Configuration:${NC}"
echo -e "  Load Duration (before backup): ${CYAN}${LOAD_DURATION_BEFORE}s${NC}"
echo -e "  Load Duration (after backup):  ${CYAN}${LOAD_DURATION_AFTER}s${NC}"
echo -e "  Transaction Count:             ${CYAN}${TRANSACTION_COUNT}${NC}"
echo -e "  Concurrent Workers:            ${CYAN}${CONCURRENT_WORKERS}${NC}"
echo -e "  Skip Terraform:                ${CYAN}${SKIP_TERRAFORM}${NC}"
echo ""

# Activate virtual environment if available
activate_venv

# Check prerequisites
check_prerequisites

# =============================================================================
# Step 1: Deploy Infrastructure (Optional)
# =============================================================================

if [[ "${SKIP_TERRAFORM}" != "true" ]]; then
    log_step "1/8" "Deploy Infrastructure with Terraform"
    
        # Check for required environment variable
        if [[ -z "${TF_VAR_aiven_token:-}" ]]; then
            log_error "TF_VAR_aiven_token environment variable is not set"
            echo ""
            echo "Please set your Aiven API token:"
            echo "  export TF_VAR_aiven_token=\"your_token_here\""
            echo ""
            echo "Get your token from: https://console.aiven.io/profile/tokens"
            exit 1
        fi
        
        if [[ ! -f "${TERRAFORM_DIR}/terraform.tfvars" ]]; then
            if [[ -f "${TERRAFORM_DIR}/terraform.tfvars.example" ]]; then
                log_warning "terraform.tfvars not found. Creating from example..."
                cp "${TERRAFORM_DIR}/terraform.tfvars.example" "${TERRAFORM_DIR}/terraform.tfvars"
                log_error "Please edit ${TERRAFORM_DIR}/terraform.tfvars with your configuration"
                echo ""
                echo "Required values:"
                echo "  - aiven_project: Your Aiven project name (from https://console.aiven.io/)"
                echo ""
                echo "Optional (with defaults):"
                echo "  - cloud_region: Cloud region (default: google-us-east1)"
                echo "  - service_plan: Service plan (default: business-4)"
                echo ""
                echo "Note: API token is read from TF_VAR_aiven_token environment variable"
                echo "See README.md for detailed instructions."
                exit 1
            fi
        fi
    
    cd "${TERRAFORM_DIR}"
    
    log_info "Initializing Terraform..."
    terraform init -input=false
    
    log_info "Planning infrastructure..."
    terraform plan -out=tfplan -input=false
    
    log_info "Applying infrastructure..."
    terraform apply -input=false tfplan
    
    log_success "Infrastructure deployed!"
    
    cd "${PROJECT_DIR}"
else
    log_step "1/8" "Skip Terraform (using existing infrastructure)"
    log_info "SKIP_TERRAFORM=true, assuming infrastructure exists"
fi

# =============================================================================
# Step 2: Load Environment
# =============================================================================

log_step "2/8" "Load Environment Configuration"

if [[ -f "${PROJECT_DIR}/.env.generated" ]]; then
    source "${PROJECT_DIR}/.env.generated"
    log_success "Loaded .env.generated"
elif [[ -f "${PROJECT_DIR}/.env" ]]; then
    source "${PROJECT_DIR}/.env"
    log_success "Loaded .env"
else
    log_error "No environment file found!"
    log_error "Run terraform apply or create .env file"
    exit 1
fi

# Validate connection
log_info "Testing database connection..."
if psql "${PRIMARY_URI}" -c "SELECT 1" >/dev/null 2>&1; then
    log_success "Database connection successful"
else
    log_error "Cannot connect to database"
    exit 1
fi

# =============================================================================
# Step 3: Create Database Schema
# =============================================================================

log_step "3/8" "Create Database Schema"

log_info "Running setup script..."
chmod +x "${SCRIPT_DIR}/setup.sh"
"${SCRIPT_DIR}/setup.sh"

log_success "Database schema created"

# =============================================================================
# Step 4: Start Load Generation (Background)
# =============================================================================

log_step "4/8" "Start Load Generation"

log_info "Starting load generator in background..."
log_info "Transactions: ${TRANSACTION_COUNT}, Workers: ${CONCURRENT_WORKERS}"
log_info "Txn delay: ${TX_DELAY_MIN}s - ${TX_DELAY_MAX}s"

# Export environment for the Python script
export TRANSACTION_COUNT
export CONCURRENT_WORKERS
export RUN_INDEFINITELY=true
export TX_DELAY_MIN
export TX_DELAY_MAX

# Start load generator in background
python3 "${SCRIPT_DIR}/generate_load.py" &
LOAD_PID=$!

log_success "Load generator started (PID: ${LOAD_PID})"

# =============================================================================
# Step 5: Wait for Transactions to Build Up
# =============================================================================

log_step "5/8" "Wait for Transactions to Build Up"

log_info "Allowing transactions to accumulate before backup..."
countdown "${LOAD_DURATION_BEFORE}" "Building transactions"

# Check current stats
CUSTOMER_COUNT=$(psql "${PRIMARY_URI}" -t -c "SELECT COUNT(*) FROM customers" 2>/dev/null | tr -d ' ')
ORDER_COUNT=$(psql "${PRIMARY_URI}" -t -c "SELECT COUNT(*) FROM orders" 2>/dev/null | tr -d ' ')
log_info "Current state: ${CUSTOMER_COUNT} customers, ${ORDER_COUNT} orders"

# =============================================================================
# Step 6: Take Backup from Replica
# =============================================================================

log_step "6/8" "Take Backup from Replica (While Load Continues)"

log_info "Backup will capture consistent snapshot via MVCC"
log_info "Load generator continues running in background..."

chmod +x "${SCRIPT_DIR}/backup_from_replica.sh"
"${SCRIPT_DIR}/backup_from_replica.sh"

# Capture the backup file path
BACKUP_FILE=$(ls -t "${RESULTS_DIR}"/backup_*.sql 2>/dev/null | head -1)

if [[ -z "${BACKUP_FILE}" ]]; then
    log_error "No backup file found!"
    exit 1
fi

log_success "Backup complete: ${BACKUP_FILE}"

# Optional: run a second backup from the primary to compare performance impact
if [[ "${RUN_PRIMARY_BACKUP}" == "true" ]]; then
    log_step "6b/8" "Take Backup from Primary (Performance Impact Test)"
    log_warning "Primary backup may increase buffer reads and impact write throughput"
    BACKUP_TARGET=primary "${SCRIPT_DIR}/backup_from_replica.sh"
    BACKUP_FILE_PRIMARY=$(ls -t "${RESULTS_DIR}"/backup_*.sql 2>/dev/null | head -1)
    log_success "Primary backup complete: ${BACKUP_FILE_PRIMARY}"
fi

# =============================================================================
# Step 7: Continue Load After Backup
# =============================================================================

log_step "7/8" "Continue Load After Backup"

log_info "Continuing transactions after backup..."
countdown "${LOAD_DURATION_AFTER}" "Post-backup load"

# Get final stats
CUSTOMER_COUNT_FINAL=$(psql "${PRIMARY_URI}" -t -c "SELECT COUNT(*) FROM customers" 2>/dev/null | tr -d ' ')
ORDER_COUNT_FINAL=$(psql "${PRIMARY_URI}" -t -c "SELECT COUNT(*) FROM orders" 2>/dev/null | tr -d ' ')

log_info "Final state: ${CUSTOMER_COUNT_FINAL} customers, ${ORDER_COUNT_FINAL} orders"
log_info "New records since backup: $((CUSTOMER_COUNT_FINAL - CUSTOMER_COUNT)) customers, $((ORDER_COUNT_FINAL - ORDER_COUNT)) orders"

# Stop load generator
log_info "Stopping load generator..."
kill "${LOAD_PID}" 2>/dev/null || true
wait "${LOAD_PID}" 2>/dev/null || true
unset LOAD_PID

log_success "Load generation complete"

# =============================================================================
# Step 8: Verify Backup Consistency
# =============================================================================

log_step "8/8" "Verify Backup Consistency"

log_info "Running consistency verification on backup..."
log_info "Backup file: ${BACKUP_FILE}"

python3 "${SCRIPT_DIR}/verify_consistency.py" --backup-file "${BACKUP_FILE}"
VERIFY_EXIT_CODE=$?

# =============================================================================
# Final Summary
# =============================================================================

END_TIME=$(date +%s)
TOTAL_DURATION=$((END_TIME - START_TIME))

echo ""
echo -e "${CYAN}╔══════════════════════════════════════════════════════════════════════════════╗${NC}"
echo -e "${CYAN}║                           Test Execution Complete                            ║${NC}"
echo -e "${CYAN}╠══════════════════════════════════════════════════════════════════════════════╣${NC}"
echo -e "${CYAN}║${NC}                                                                              ${CYAN}║${NC}"
echo -e "${CYAN}║${NC}  Total Duration:      ${GREEN}${TOTAL_DURATION} seconds${NC}                                          ${CYAN}║${NC}"
echo -e "${CYAN}║${NC}  Transactions Before: ${GREEN}${CUSTOMER_COUNT}${NC} customers, ${GREEN}${ORDER_COUNT}${NC} orders                       ${CYAN}║${NC}"
echo -e "${CYAN}║${NC}  Transactions After:  ${GREEN}${CUSTOMER_COUNT_FINAL}${NC} customers, ${GREEN}${ORDER_COUNT_FINAL}${NC} orders                      ${CYAN}║${NC}"
echo -e "${CYAN}║${NC}  Backup File:         ${BACKUP_FILE}              ${CYAN}║${NC}"
echo -e "${CYAN}║${NC}                                                                              ${CYAN}║${NC}"

if [[ ${VERIFY_EXIT_CODE} -eq 0 ]]; then
    echo -e "${CYAN}║${NC}  Consistency:         ${GREEN}✅ ALL TESTS PASSED${NC}                                    ${CYAN}║${NC}"
    echo -e "${CYAN}║${NC}                                                                              ${CYAN}║${NC}"
    echo -e "${CYAN}║${NC}  ${GREEN}Replica backup consistency has been verified!${NC}                              ${CYAN}║${NC}"
else
    echo -e "${CYAN}║${NC}  Consistency:         ${RED}❌ SOME TESTS FAILED${NC}                                   ${CYAN}║${NC}"
    echo -e "${CYAN}║${NC}                                                                              ${CYAN}║${NC}"
    echo -e "${CYAN}║${NC}  ${YELLOW}Review the verification report for details.${NC}                               ${CYAN}║${NC}"
fi

echo -e "${CYAN}║${NC}                                                                              ${CYAN}║${NC}"
echo -e "${CYAN}╚══════════════════════════════════════════════════════════════════════════════╝${NC}"
echo ""

# List generated reports
echo -e "${BOLD}Generated Reports:${NC}"
ls -la "${RESULTS_DIR}"/*.md "${RESULTS_DIR}"/*.json 2>/dev/null | while read -r line; do
    echo "  ${line}"
done
echo ""

# Cleanup option
if [[ "${SKIP_CLEANUP}" != "true" ]]; then
    echo -e "${YELLOW}To destroy infrastructure, run:${NC}"
    echo "  cd terraform && terraform destroy"
    echo ""
fi

exit ${VERIFY_EXIT_CODE}
