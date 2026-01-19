"""
pytest configuration and shared fixtures.
"""

import os
from pathlib import Path

import pytest
import psycopg2
from dotenv import load_dotenv


def pytest_addoption(parser):
    """Add custom pytest options."""
    parser.addoption(
        "--db-uri",
        action="store",
        default=None,
        help="Database URI to test against"
    )


@pytest.fixture(scope="session")
def db_uri(request):
    """Get database URI from command line or environment."""
    uri = request.config.getoption("--db-uri")
    if uri:
        return uri
    
    # Load from environment
    project_dir = Path(__file__).parent.parent
    env_generated = project_dir / ".env.generated"
    env_file = project_dir / ".env"
    
    if env_generated.exists():
        load_dotenv(env_generated)
    elif env_file.exists():
        load_dotenv(env_file)
    
    return os.getenv("PRIMARY_URI", "postgresql://localhost/consistency_test")


@pytest.fixture(scope="session")
def db_connection(db_uri):
    """Create database connection for tests."""
    conn = psycopg2.connect(db_uri)
    yield conn
    conn.close()


@pytest.fixture
def cursor(db_connection):
    """Create a cursor for each test."""
    cursor = db_connection.cursor()
    yield cursor
    cursor.close()


@pytest.fixture(scope="session")
def project_dir():
    """Get the project root directory."""
    return Path(__file__).parent.parent


@pytest.fixture(scope="session")
def results_dir(project_dir):
    """Get the results directory."""
    results = project_dir / "results"
    results.mkdir(exist_ok=True)
    return results
