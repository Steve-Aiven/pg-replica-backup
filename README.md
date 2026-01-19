# PostgreSQL Replica Backup Consistency Test

> This project demonstrates that PostgreSQL replica backups maintain full transactional 
> consistency, proving that backing up from replicas is both safe and performant.

## ⚠️ Disclaimer

**This software is provided "AS IS", without warranty of any kind, express or implied, including but not limited to the warranties of merchantability, fitness for a particular purpose and noninfringement. In no event shall the authors or copyright holders be liable for any claim, damages or other liability, whether in an action of contract, tort or otherwise, arising from, out of or in connection with the software or the use or other dealings in the software.**

**No Support**: This project is provided as-is with no support, maintenance, or updates. Use at your own risk.

## 🎯 Purpose

This test framework addresses common concerns about taking backups from PostgreSQL replicas:

| Concern | Reality | This Test Proves |
|---------|---------|------------------|
| "Different tables might not be captured consistently" | **FALSE** - pg_dump uses MVCC snapshot | ✅ Zero referential integrity violations |
| "pg_dump would invalidate shared buffers pool" | **MITIGATED** - Runs on replica | ✅ Zero impact on primary performance |
| "Transactions might be partially captured" | **FALSE** - Atomic transaction capture | ✅ All transactions complete or absent |

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              AIVEN CLOUD                                     │
│                                                                             │
│  ┌─────────────────────┐         WAL Stream          ┌──────────────────┐  │
│  │   PRIMARY NODE      │ ─────────────────────────▶  │   REPLICA NODE   │  │
│  │   (business-4)      │                             │   (standby)      │  │
│  │                     │                             │                  │  │
│  │  ┌───────────────┐  │                             │  ┌────────────┐  │  │
│  │  │ Shared Buffer │  │     Zero Impact             │  │  pg_dump   │  │  │
│  │  │    Pool       │  │  ◀───────────────────────── │  │  (backup)  │  │  │
│  │  └───────────────┘  │                             │  └────────────┘  │  │
│  │         ▲           │                             │        │         │  │
│  │         │           │                             │        ▼         │  │
│  │  ┌──────┴────────┐  │                             │  ┌────────────┐  │  │
│  │  │ LOAD GENERATOR│  │                             │  │ CONSISTENT │  │  │
│  │  │ (100 threads) │  │                             │  │  SNAPSHOT  │  │  │
│  │  └───────────────┘  │                             │  │   (MVCC)   │  │  │
│  └─────────────────────┘                             │  └────────────┘  │  │
│                                                      └──────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
                         ┌─────────────────────┐
                         │  CONSISTENCY TESTS  │
                         ├─────────────────────┤
                         │ ✓ Referential Integ │
                         │ ✓ Transaction Atom  │
                         │ ✓ Ordering Valid    │
                         │ ✓ Timestamp Consist │
                         │ ✓ Business Logic    │
                         └─────────────────────┘
```

## 🚀 Quick Start

### Prerequisites

- Terraform >= 1.0
- Python >= 3.9
- PostgreSQL client tools (pg_dump, psql) - **Version must match server version (16.x)**
- Aiven account with API token

**Install PostgreSQL Client Tools:**

The PostgreSQL client tools version must match your server version (PostgreSQL 16):

```bash
# macOS (Homebrew)
brew install postgresql@16
echo 'export PATH="/opt/homebrew/opt/postgresql@16/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc

# Verify installation
psql --version  # Should show 16.x
pg_dump --version  # Should show 16.x
```

**Install Python Dependencies:**

```bash
# Create and activate a virtual environment (recommended)
python3 -m venv venv
source venv/bin/activate  # On macOS/Linux
# or: venv\Scripts\activate  # On Windows

# Install dependencies
pip install -r requirements.txt
```

**Note:** You'll need to activate the virtual environment before running Python scripts:
```bash
source venv/bin/activate
```

### 1. Setup Environment

**Set Aiven API Token:**
```bash
# The API token is read from the TF_VAR_aiven_token environment variable
export TF_VAR_aiven_token="your_aiven_api_token_here"
```

Get your API token from: [Aiven Console - API Tokens](https://console.aiven.io/profile/tokens)

**Configure Terraform Variables:**
```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars and set:
#   - aiven_project: Your Aiven project name
#   - cloud_region: Your preferred region (e.g., google-us-east1)
#   - service_plan: Plan with standby nodes (e.g., business-4)
```

### 2. Deploy Infrastructure

```bash
cd terraform
terraform init
terraform plan
terraform apply
```

**After deployment**, Terraform automatically generates `.env.generated` in the project root with all connection details. You don't need to manually configure connection strings - they're obtained from Terraform outputs.

**Note:** The `.env.example` file is just a template. After running `terraform apply`, use the auto-generated `.env.generated` file which contains all the correct connection details.

### 3. Run the Test

```bash
# Full automated test (includes both replica and primary backup tests)
./scripts/test_scenario.sh

# Or run individual components:
./scripts/setup.sh              # Create schema
python scripts/generate_load.py  # Start load (background)
./scripts/backup_from_replica.sh # Take backup from replica
python scripts/verify_consistency.py  # Verify results
```

**Test Flow:**
1. **Setup** - Creates database schema and starts load generation
2. **Part 1: Replica Backup** - Takes backup from replica while load continues
3. **Part 2: Primary Backup** - Takes backup from primary for comparison
4. **Verification** - Verifies consistency of both backups
5. **Comparison** - Reports performance metrics comparing both approaches

**Note:** By default, both tests run. To skip the primary backup test, set:
```bash
RUN_PRIMARY_BACKUP=false ./scripts/test_scenario.sh
```

## 📊 How to Interpret Results

### Test Overview

The test framework runs **two backup scenarios** to demonstrate the difference between replica and primary backups:

1. **Part 1: Replica Backup** - Takes backup from the read-only replica (standby node)
2. **Part 2: Primary Backup** - Takes backup from the primary instance for comparison

Both backups are verified for consistency, and performance metrics are compared to show the impact on the primary database.

### Success Criteria

| Test | Pass Condition | What It Proves |
|------|----------------|----------------|
| Referential Integrity | 0 orphaned orders | Tables captured consistently |
| Transaction Atomicity | 0 partial transactions | MVCC snapshot works correctly |
| Transaction Ordering | No gaps in visible IDs | Consistent point-in-time |
| Timestamp Consistency | No future timestamps | Single snapshot moment |
| Business Logic | Amounts match, valid states | Data integrity preserved |

### Part 1: Replica Backup Results

The replica backup test demonstrates:
- ✅ **Zero impact on primary performance** - Backup runs entirely on the replica
- ✅ **Primary buffer pool unaffected** - No increased disk reads on primary
- ✅ **Consistent snapshot** - MVCC ensures transactional consistency
- ✅ **Minimal replica lag** - Backup doesn't interfere with replication

### Part 2: Primary Backup Comparison

The primary backup test (Part 2) runs immediately after the replica backup to provide a direct comparison:

**What It Measures:**
- **Buffer pool impact** - Tracks `blks_read` and `blks_hit` from `pg_stat_database`
- **Transaction throughput** - Monitors transactions per second during backup
- **Backup duration** - Compares backup time between replica and primary
- **Load impact** - Measures how backup affects concurrent write operations

**Expected Findings:**
- Primary backup may show increased buffer reads (`blks_read` delta)
- Primary backup may impact transaction throughput during backup
- Both backups maintain identical consistency (same MVCC guarantees)
- Replica backup has **zero impact** on primary, while primary backup may affect performance

**Key Insight:** Both backups are equally consistent, but replica backups avoid impacting production workloads.

### Sample Output

```
╔══════════════════════════════════════════════════════════════════════════════╗
║           PostgreSQL Replica Backup Consistency Test Results                  ║
╠══════════════════════════════════════════════════════════════════════════════╣
║                                                                              ║
║  Test 1: Referential Integrity                                    ✅ PASSED ║
║  ├─ Orphaned orders: 0                                                       ║
║  └─ All 1,547 orders reference valid parent records                         ║
║                                                                              ║
║  Test 2: Transaction Atomicity                                    ✅ PASSED ║
║  ├─ Complete transactions: 312                                              ║
║  ├─ Partial transactions: 0                                                 ║
║  └─ All operations within each transaction captured                         ║
║                                                                              ║
║  Test 3: Transaction Ordering                                     ✅ PASSED ║
║  ├─ Transaction ID range: 1000 - 1312                                       ║
║  ├─ Gaps detected: 0                                                        ║
║  └─ Consistent with single snapshot                                         ║
║                                                                              ║
║  Test 4: Timestamp Consistency                                    ✅ PASSED ║
║  ├─ Backup timestamp: 2026-01-19 10:15:32                                   ║
║  ├─ Records with future timestamps: 0                                       ║
║  └─ Max record timestamp: 2026-01-19 10:15:31                               ║
║                                                                              ║
║  Test 5: Business Logic                                           ✅ PASSED ║
║  ├─ Order amount validation: OK                                             ║
║  └─ Status transitions: Valid                                               ║
║                                                                              ║
╠══════════════════════════════════════════════════════════════════════════════╣
║  OVERALL RESULT: ✅ ALL TESTS PASSED                                         ║
║                                                                              ║
║  • Replica backups ARE transactionally consistent                           ║
║  • Primary performance was NOT affected                                      ║
║  • Replica lag remained < 100ms during backup                               ║
╚══════════════════════════════════════════════════════════════════════════════╝
```

## 🔬 Why Replica Backups ARE Consistent

### PostgreSQL Streaming Replication

1. **Write-Ahead Logging (WAL)**
   - All changes written to WAL before data files
   - WAL records streamed to replica in order
   - Replica applies records in exact same order

2. **MVCC (Multi-Version Concurrency Control)**
   - pg_dump acquires a consistent snapshot at start
   - Snapshot sees only committed transactions
   - Same transaction ID boundaries across all tables

3. **Crash-Recovery Consistency**
   - Backup includes pg_start_backup/pg_stop_backup markers
   - Recovery applies WAL to consistent state
   - Identical to recovering from crash

### Key PostgreSQL Documentation References

- [Streaming Replication](https://www.postgresql.org/docs/16/warm-standby.html#STREAMING-REPLICATION)
- [pg_basebackup](https://www.postgresql.org/docs/16/app-pgbasebackup.html)
- [MVCC](https://www.postgresql.org/docs/16/mvcc.html)
- [WAL Configuration](https://www.postgresql.org/docs/16/wal-configuration.html)

## 📁 Project Structure

```
pg-replica-backup-test/
├── README.md                    # This file
├── terraform/
│   ├── main.tf                  # Aiven PostgreSQL service definition
│   ├── variables.tf             # Configuration variables
│   ├── outputs.tf               # Connection URIs
│   └── terraform.tfvars         # Your credentials (gitignored)
├── scripts/
│   ├── setup.sh                 # Database schema initialization
│   ├── generate_load.py         # Concurrent transaction simulator
│   ├── backup_from_replica.sh   # Replica backup script
│   ├── verify_consistency.py    # Consistency verification tests
│   └── test_scenario.sh         # Full test orchestration
├── tests/
│   ├── test_consistency.py      # pytest consistency tests
│   └── test_performance.py      # Performance benchmarks
├── results/
│   └── .gitkeep                 # Test results stored here
├── requirements.txt             # Python dependencies
├── .env.example                 # Environment template (optional)
└── .env.generated               # Auto-generated by Terraform (after apply)
```

## 🔧 Configuration

### Required Setup

**1. Aiven API Token (Environment Variable):**
```bash
export TF_VAR_aiven_token="your_aiven_api_token_here"
```
Get your token from: [Aiven Console - API Tokens](https://console.aiven.io/profile/tokens)

**2. Terraform Variables (terraform.tfvars):**

| Variable | Default | Required | Description |
|----------|---------|----------|-------------|
| `aiven_project` | - | **Yes** | Aiven project name |
| `cloud_region` | `google-us-east1` | No | Cloud provider and region |
| `service_plan` | `business-4` | No | Plan with standby nodes |
| `service_name` | `pg-consistency-test` | No | PostgreSQL service name |
| `pg_version` | `16` | No | PostgreSQL version |

### Auto-Generated Configuration

After running `terraform apply`, the following are automatically generated in `.env.generated`:

| Variable | Description |
|----------|-------------|
| `PRIMARY_URI` | Primary PostgreSQL connection URI |
| `REPLICA_URI` | Replica PostgreSQL connection URI |
| `PRIMARY_HOST`, `PRIMARY_PORT`, etc. | Individual connection components |
| `TEST_USER`, `TEST_PASSWORD` | Test user credentials |

**You don't need to manually configure these** - they're obtained from Terraform outputs.

## 🧪 Test Scenarios

### Basic Consistency Test (Default)

```bash
./scripts/test_scenario.sh
```

- 100 concurrent transactions
- 30-second load before backup
- 30-second load during backup
- Full consistency verification

### Extended Stress Test

```bash
TRANSACTION_COUNT=500 LOAD_DURATION=120 ./scripts/test_scenario.sh
```

### Replica Lag Test

```bash
# Simulate high replica lag scenario
REPLICA_LAG_THRESHOLD=5000 ./scripts/test_scenario.sh
```

## 📈 Performance Metrics

The test captures and reports metrics for both replica and primary backups:

| Metric | Description | Replica Backup | Primary Backup |
|--------|-------------|----------------|----------------|
| Transactions/second | Load generator throughput | Unaffected | May decrease |
| Backup duration | Time to complete pg_dump | Similar | Similar |
| Backup size | Size of backup file | Same | Same |
| Replica lag | Delay between primary and replica | Minimal | N/A |
| Buffer reads (`blks_read`) | Disk reads during backup | Zero on primary | Increased on primary |
| Buffer hits (`blks_hit`) | Cache hits during backup | Unaffected | May decrease |
| Primary impact | Impact on production workload | **Zero** | **Measurable** |

**Comparison Results:**

The metadata files (`backup_metadata_*.json`) contain detailed metrics for both backups:
- `primary_stats.delta.blks_read` - Buffer reads during backup
- `primary_stats.delta.blks_hit` - Buffer hits during backup  
- `backup_activity.transactions_per_second` - Transaction throughput during backup

Compare these metrics between the replica and primary backup runs to see the performance difference.

## 🛡️ Security Notes

- API tokens are stored in `.env` (gitignored)
- Terraform state contains sensitive data (use remote backend in production)
- All connections use SSL by default
- No sensitive data in test schema

## 🔗 Related Resources

- [Aiven PostgreSQL Documentation](https://aiven.io/docs/products/postgresql)
- [PostgreSQL High Availability](https://www.postgresql.org/docs/current/high-availability.html)
- [Backup Best Practices](https://www.postgresql.org/docs/current/backup.html)

## 📝 License

MIT License - See LICENSE file for details.

---

**Result**: This test framework conclusively demonstrates that PostgreSQL replica backups 
maintain full transactional consistency when using properly configured replica-based backup strategies.
