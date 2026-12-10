import os
from dotenv import load_dotenv
from neo4j import GraphDatabase

load_dotenv()


class Neo4jConnection:
    def __init__(self):
        self.uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
        self.user = os.getenv("NEO4J_USER", "neo4j")
        self.password = os.getenv("NEO4J_PASSWORD")
        self.driver = None

    def _get_driver(self):
        if not self.password:
            raise RuntimeError("NEO4J_PASSWORD must be configured in the environment.")
        if self.driver is None:
            self.driver = GraphDatabase.driver(
                self.uri, auth=(self.user, self.password)
            )
        return self.driver

    def close(self):
        if self.driver is not None:
            self.driver.close()
            self.driver = None

    def check_status(self) -> str:
        try:
            self._get_driver().verify_connectivity()
            return "connected"
        except Exception as e:
            return f"error: {type(e).__name__} - {e}"

    def run_query(self, query: str, params: dict | None = None) -> list[dict]:
        with self._get_driver().session() as session:
            result = session.run(query, params or {})
            return [record.data() for record in result]

    def execute_write(self, work):
        with self._get_driver().session() as session:
            return session.execute_write(work)


db = Neo4jConnection()