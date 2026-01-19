#!/usr/bin/env python3
"""
PostgreSQL Replica Backup Consistency Test - Load Generator

This script simulates concurrent transactions on the primary database to test
backup consistency. It creates realistic transaction patterns:
- Each transaction inserts 1 customer and 3-5 orders
- All operations are logged in transaction_log with expected counts
- This allows verification that backups capture complete transactions

This addresses common backup consistency concerns:
- Each transaction commits atomically; backup sees all or nothing
- transaction_log records expected_operations count, we verify all present
"""

import asyncio
import logging
import os
import random
import threading
import itertools
import signal
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import psycopg2
from psycopg2 import sql
from psycopg2.extras import execute_values
from dotenv import load_dotenv
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich.table import Table
from rich.text import Text

# =============================================================================
# Configuration
# =============================================================================

console = Console()

# Load environment variables
script_dir = Path(__file__).parent
project_dir = script_dir.parent

# Try generated env first, then .env
env_generated = project_dir / ".env.generated"
env_file = project_dir / ".env"

if env_generated.exists():
    load_dotenv(env_generated)
elif env_file.exists():
    load_dotenv(env_file)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(project_dir / 'results' / 'load_generator.log', mode='a')
    ]
)
logger = logging.getLogger(__name__)


@dataclass
class LoadConfig:
    """Configuration for load generation."""
    # Connection settings
    primary_uri: str = field(default_factory=lambda: os.getenv('PRIMARY_URI', ''))
    primary_host: str = field(default_factory=lambda: os.getenv('PRIMARY_HOST', 'localhost'))
    primary_port: int = field(default_factory=lambda: int(os.getenv('PRIMARY_PORT', '5432')))
    primary_user: str = field(default_factory=lambda: os.getenv('PRIMARY_USER', 'postgres'))
    primary_password: str = field(default_factory=lambda: os.getenv('PRIMARY_PASSWORD', ''))
    primary_database: str = field(default_factory=lambda: os.getenv('PRIMARY_DATABASE', 'consistency_test'))
    
    # Load settings
    num_transactions: int = field(default_factory=lambda: int(os.getenv('TRANSACTION_COUNT', '100')))
    concurrent_workers: int = field(default_factory=lambda: int(os.getenv('CONCURRENT_WORKERS', '10')))
    orders_per_customer_min: int = 3
    orders_per_customer_max: int = 5
    order_amount_min: float = 10.0
    order_amount_max: float = 1000.0
    
    # Runtime control
    run_indefinitely: bool = field(default_factory=lambda: os.getenv('RUN_INDEFINITELY', 'false').lower() == 'true')
    duration_seconds: int = field(default_factory=lambda: int(os.getenv('LOAD_DURATION', '60')))
    
    # Load pacing
    tx_delay_min: float = field(default_factory=lambda: float(os.getenv('TX_DELAY_MIN', '0.0')))
    tx_delay_max: float = field(default_factory=lambda: float(os.getenv('TX_DELAY_MAX', '0.01')))
    ui_refresh_delay: float = field(default_factory=lambda: float(os.getenv('UI_REFRESH_DELAY', '0.05')))
    
    def get_connection_string(self) -> str:
        """Build connection string."""
        if self.primary_uri:
            return self.primary_uri
        return f"postgresql://{self.primary_user}:{self.primary_password}@{self.primary_host}:{self.primary_port}/{self.primary_database}?sslmode=require"


@dataclass
class TransactionStats:
    """Statistics for load generation."""
    started_at: datetime = field(default_factory=datetime.now)
    transactions_completed: int = 0
    transactions_failed: int = 0
    customers_created: int = 0
    orders_created: int = 0
    total_order_amount: float = 0.0
    last_transaction_id: Optional[int] = None
    min_transaction_time_ms: float = float('inf')
    max_transaction_time_ms: float = 0.0
    total_transaction_time_ms: float = 0.0
    
    @property
    def elapsed_seconds(self) -> float:
        return (datetime.now() - self.started_at).total_seconds()
    
    @property
    def transactions_per_second(self) -> float:
        if self.elapsed_seconds == 0:
            return 0
        return self.transactions_completed / self.elapsed_seconds
    
    @property
    def avg_transaction_time_ms(self) -> float:
        if self.transactions_completed == 0:
            return 0
        return self.total_transaction_time_ms / self.transactions_completed


# Global state
stats = TransactionStats()
shutdown_requested = False


def signal_handler(signum, frame):
    """Handle shutdown signals gracefully."""
    global shutdown_requested
    console.print("\n[yellow]Shutdown requested, finishing current transactions...[/yellow]")
    shutdown_requested = True


signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)


# =============================================================================
# Database Operations
# =============================================================================

def get_connection(config: LoadConfig):
    """Create a database connection."""
    return psycopg2.connect(config.get_connection_string())


def execute_transaction(config: LoadConfig, transaction_num: int) -> bool:
    """
    Execute a single transaction that creates a customer and orders.
    
    This transaction is designed to test backup consistency:
    1. Insert customer (parent record)
    2. Insert 3-5 orders (child records with FK)
    3. Log all operations to transaction_log
    
    If backup captures this partially, consistency checks will fail:
    - Orders without customer = FK violation
    - Incomplete transaction_log = atomicity violation
    """
    global stats
    
    start_time = time.time()
    conn = None
    
    try:
        conn = get_connection(config)
        conn.autocommit = False
        cursor = conn.cursor()
        
        # Determine number of orders for this customer
        num_orders = random.randint(
            config.orders_per_customer_min, 
            config.orders_per_customer_max
        )
        
        # Total operations: 1 customer + N orders + (1 + N) log entries
        # But for consistency check, we track customer + orders
        expected_operations = 1 + num_orders  # 1 customer + N orders
        
        # Get transaction ID at start
        cursor.execute("SELECT txid_current()")
        txid = cursor.fetchone()[0]
        
        # Generate customer data
        customer_name = f"Customer_{transaction_num}_{random.randint(1000, 9999)}"
        customer_email = f"{customer_name.lower()}@example.com"
        
        # Insert customer
        cursor.execute("""
            INSERT INTO customers (name, email, txid)
            VALUES (%s, %s, %s)
            RETURNING customer_id
        """, (customer_name, customer_email, txid))
        customer_id = cursor.fetchone()[0]
        
        # Log customer insert
        cursor.execute("""
            INSERT INTO transaction_log 
                (transaction_id, operation, table_name, record_id, expected_operations, operation_sequence)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (txid, 'INSERT', 'customers', customer_id, expected_operations, 1))
        
        # Insert orders
        order_ids = []
        total_amount = 0.0
        
        for order_seq in range(num_orders):
            amount = round(random.uniform(config.order_amount_min, config.order_amount_max), 2)
            status = random.choice(['pending', 'processing', 'shipped'])
            
            cursor.execute("""
                INSERT INTO orders (customer_id, amount, status, txid)
                VALUES (%s, %s, %s, %s)
                RETURNING order_id
            """, (customer_id, amount, status, txid))
            order_id = cursor.fetchone()[0]
            order_ids.append(order_id)
            total_amount += amount
            
            # Log order insert
            cursor.execute("""
                INSERT INTO transaction_log 
                    (transaction_id, operation, table_name, record_id, expected_operations, operation_sequence)
                VALUES (%s, %s, %s, %s, %s, %s)
            """, (txid, 'INSERT', 'orders', order_id, expected_operations, 2 + order_seq))
        
        # Commit the transaction
        conn.commit()
        
        # Update statistics
        end_time = time.time()
        transaction_time_ms = (end_time - start_time) * 1000
        
        stats.transactions_completed += 1
        stats.customers_created += 1
        stats.orders_created += num_orders
        stats.total_order_amount += total_amount
        stats.last_transaction_id = txid
        stats.total_transaction_time_ms += transaction_time_ms
        stats.min_transaction_time_ms = min(stats.min_transaction_time_ms, transaction_time_ms)
        stats.max_transaction_time_ms = max(stats.max_transaction_time_ms, transaction_time_ms)
        
        logger.debug(
            f"Transaction {transaction_num} completed: txid={txid}, "
            f"customer={customer_id}, orders={len(order_ids)}, "
            f"time={transaction_time_ms:.2f}ms"
        )
        
        return True
        
    except Exception as e:
        stats.transactions_failed += 1
        logger.error(f"Transaction {transaction_num} failed: {e}")
        if conn:
            conn.rollback()
        return False
        
    finally:
        if conn:
            conn.close()


def worker(config: LoadConfig, transaction_range: range) -> None:
    """Worker function for concurrent transaction execution."""
    for tx_num in transaction_range:
        if shutdown_requested:
            break
        execute_transaction(config, tx_num)
        # Optional delay to control throughput
        if config.tx_delay_max > 0:
            time.sleep(random.uniform(config.tx_delay_min, config.tx_delay_max))


def worker_forever(config: LoadConfig, tx_counter, counter_lock: threading.Lock) -> None:
    """Worker loop for indefinite load generation."""
    while not shutdown_requested:
        with counter_lock:
            tx_num = next(tx_counter)
        execute_transaction(config, tx_num)
        if config.tx_delay_max > 0:
            time.sleep(random.uniform(config.tx_delay_min, config.tx_delay_max))


# =============================================================================
# Display Functions
# =============================================================================

def create_stats_table() -> Table:
    """Create a rich table with current statistics."""
    table = Table(title="Load Generation Statistics", expand=True)
    
    table.add_column("Metric", style="cyan", no_wrap=True)
    table.add_column("Value", style="green", justify="right")
    
    table.add_row("Elapsed Time", f"{stats.elapsed_seconds:.1f}s")
    table.add_row("Transactions Completed", str(stats.transactions_completed))
    table.add_row("Transactions Failed", str(stats.transactions_failed))
    table.add_row("Transactions/Second", f"{stats.transactions_per_second:.2f}")
    table.add_row("", "")
    table.add_row("Customers Created", str(stats.customers_created))
    table.add_row("Orders Created", str(stats.orders_created))
    table.add_row("Total Order Amount", f"${stats.total_order_amount:,.2f}")
    table.add_row("", "")
    table.add_row("Avg Transaction Time", f"{stats.avg_transaction_time_ms:.2f}ms")
    table.add_row("Min Transaction Time", f"{stats.min_transaction_time_ms:.2f}ms" if stats.min_transaction_time_ms != float('inf') else "N/A")
    table.add_row("Max Transaction Time", f"{stats.max_transaction_time_ms:.2f}ms")
    table.add_row("", "")
    table.add_row("Last Transaction ID", str(stats.last_transaction_id or "N/A"))
    
    return table


def run_with_progress(config: LoadConfig) -> None:
    """Run load generation with progress display."""
    console.print(Panel.fit(
        "[bold cyan]PostgreSQL Replica Backup Consistency Test[/bold cyan]\n"
        "[dim]Load Generator - Creating concurrent transactions[/dim]",
        border_style="cyan"
    ))
    
    console.print(f"\n[dim]Configuration:[/dim]")
    console.print(f"  Transactions: {config.num_transactions}")
    console.print(f"  Workers: {config.concurrent_workers}")
    console.print(f"  Orders per customer: {config.orders_per_customer_min}-{config.orders_per_customer_max}")
    console.print(f"  Run indefinitely: {config.run_indefinitely}")
    if not config.run_indefinitely:
        console.print(f"  Duration: {config.duration_seconds}s")
    console.print()
    
    # Divide transactions among workers
    transactions_per_worker = config.num_transactions // config.concurrent_workers
    extra_transactions = config.num_transactions % config.concurrent_workers
    
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console
    ) as progress:
        
        if config.run_indefinitely:
            task = progress.add_task("[cyan]Generating load (press Ctrl+C to stop)...", total=None)
            
            tx_counter = itertools.count()
            counter_lock = threading.Lock()
            with ThreadPoolExecutor(max_workers=config.concurrent_workers) as executor:
                futures = [
                    executor.submit(worker_forever, config, tx_counter, counter_lock)
                    for _ in range(config.concurrent_workers)
                ]
                while not shutdown_requested and any(not f.done() for f in futures):
                    progress.update(
                        task,
                        description=f"[cyan]Elapsed: {stats.elapsed_seconds:.0f}s | Transactions: {stats.transactions_completed}"
                    )
                    time.sleep(config.ui_refresh_delay)
                    
        else:
            task = progress.add_task("[cyan]Generating transactions...", total=config.num_transactions)
            
            with ThreadPoolExecutor(max_workers=config.concurrent_workers) as executor:
                futures = []
                start_idx = 0
                
                for worker_id in range(config.concurrent_workers):
                    # Calculate range for this worker
                    worker_count = transactions_per_worker + (1 if worker_id < extra_transactions else 0)
                    tx_range = range(start_idx, start_idx + worker_count)
                    start_idx += worker_count
                    
                    future = executor.submit(worker, config, tx_range)
                    futures.append(future)
                
                # Update progress while workers run
                while any(not f.done() for f in futures):
                    progress.update(task, completed=stats.transactions_completed)
                    time.sleep(config.ui_refresh_delay)
                
                progress.update(task, completed=stats.transactions_completed)
    
    # Final statistics
    console.print()
    console.print(create_stats_table())


def save_stats(config: LoadConfig) -> None:
    """Save statistics to a file."""
    results_dir = project_dir / 'results'
    results_dir.mkdir(exist_ok=True)
    
    stats_file = results_dir / f'load_stats_{datetime.now().strftime("%Y%m%d_%H%M%S")}.txt'
    
    with open(stats_file, 'w') as f:
        f.write("PostgreSQL Replica Backup Consistency Test - Load Statistics\n")
        f.write("=" * 60 + "\n\n")
        f.write(f"Start Time: {stats.started_at.isoformat()}\n")
        f.write(f"End Time: {datetime.now().isoformat()}\n")
        f.write(f"Duration: {stats.elapsed_seconds:.2f}s\n\n")
        f.write(f"Transactions Completed: {stats.transactions_completed}\n")
        f.write(f"Transactions Failed: {stats.transactions_failed}\n")
        f.write(f"Transactions/Second: {stats.transactions_per_second:.2f}\n\n")
        f.write(f"Customers Created: {stats.customers_created}\n")
        f.write(f"Orders Created: {stats.orders_created}\n")
        f.write(f"Total Order Amount: ${stats.total_order_amount:,.2f}\n\n")
        f.write(f"Avg Transaction Time: {stats.avg_transaction_time_ms:.2f}ms\n")
        f.write(f"Min Transaction Time: {stats.min_transaction_time_ms:.2f}ms\n")
        f.write(f"Max Transaction Time: {stats.max_transaction_time_ms:.2f}ms\n")
        f.write(f"Last Transaction ID: {stats.last_transaction_id}\n")
    
    console.print(f"\n[dim]Statistics saved to: {stats_file}[/dim]")


# =============================================================================
# Main Entry Point
# =============================================================================

def main():
    """Main entry point."""
    config = LoadConfig()
    
    # Validate configuration
    if not config.primary_uri and not config.primary_host:
        console.print("[red]Error: PRIMARY_URI or PRIMARY_HOST must be set[/red]")
        console.print("[dim]Run terraform apply first, or create .env file[/dim]")
        sys.exit(1)
    
    # Ensure results directory exists
    (project_dir / 'results').mkdir(exist_ok=True)
    
    # Test connection
    console.print("[dim]Testing database connection...[/dim]")
    try:
        conn = get_connection(config)
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM customers")
        conn.close()
        console.print("[green]✓[/green] Connection successful\n")
    except Exception as e:
        console.print(f"[red]✗ Connection failed: {e}[/red]")
        sys.exit(1)
    
    # Run load generation
    try:
        run_with_progress(config)
        save_stats(config)
        
        console.print("\n[green]✓ Load generation complete![/green]")
        console.print("\n[dim]Next step: Take backup while load is running[/dim]")
        console.print("[dim]  ./scripts/backup_from_replica.sh[/dim]\n")
        
    except KeyboardInterrupt:
        console.print("\n[yellow]Load generation interrupted[/yellow]")
        save_stats(config)
    except Exception as e:
        console.print(f"\n[red]Error: {e}[/red]")
        logger.exception("Load generation failed")
        sys.exit(1)


if __name__ == "__main__":
    main()
