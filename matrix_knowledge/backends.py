"""Vector storage contract. Text and publication state stay in SQLite."""
import os
from typing import Protocol
from urllib.parse import urlsplit


class VectorStore(Protocol):
    base: str

    def create_version(self, name: str, dimensions: int) -> None: ...
    def upsert(self, name: str, points: list[dict]) -> None: ...
    def query(self, name: str, vector: list[float], limit: int) -> list[int]: ...
    def delete(self, name: str, ids: list[int]) -> None: ...
    def describe(self, name: str) -> dict: ...
    def health(self) -> bool: ...
    def retire_version(self, name: str) -> None: ...


class QdrantStore:
    def __init__(self, client):
        self.client = client
        url = os.environ['QDRANT_URL'].rstrip('/')
        parsed = urlsplit(url)
        if (not parsed.hostname or parsed.scheme not in ('http', 'https')
                or parsed.username is not None or parsed.query or parsed.fragment):
            raise ValueError('Provide a plain QDRANT_URL with credentials in QDRANT_API_KEY')
        if parsed.scheme != 'https' and os.getenv('QDRANT_API_KEY') and parsed.hostname not in (
                '127.0.0.1', 'localhost', '::1'):
            raise ValueError('Use HTTPS for authenticated remote Qdrant')
        self.base = url + '/collections/'

    def _request(self, method, path, body=None):
        token = os.getenv('QDRANT_API_KEY')
        response = self.client.request(
            method, self.base + path, json=body, follow_redirects=False,
            headers={'api-key': token} if token else {},
        )
        response.raise_for_status()
        return response.json()['result']

    def create_version(self, name, dimensions):
        self._request('PUT', name, {'vectors': {'size': dimensions, 'distance': 'Cosine'}})

    def upsert(self, name, points):
        self._request('PUT', name + '/points?wait=true', {'points': points})

    def query(self, name, vector, limit):
        result = self._request('POST', name + '/points/query',
                               dict(query=vector, limit=limit, with_payload=False))
        return [point['id'] for point in result['points']]

    def delete(self, name, ids):
        self._request('POST', name + '/points/delete?wait=true', {'points': ids})

    def describe(self, name):
        return self._request('GET', name)

    def health(self):
        response = self.client.get(self.base.removesuffix('collections/') + 'readyz',
                                   follow_redirects=False)
        return response.is_success

    def retire_version(self, name):
        self._request('DELETE', name)


def provider():
    """Only legacy QDRANT_URL implicitly enables an external backend."""
    value = os.getenv('MK_VECTOR_PROVIDER', '').strip().lower()
    if not value:
        return 'qdrant' if os.getenv('QDRANT_URL') else 'sqlite'
    if value not in ('sqlite', 'qdrant', 'milvus', 'zilliz', 'neon', 'supabase', 'pgvector'):
        raise ValueError('Unknown MK_VECTOR_PROVIDER')
    return value


def make_store(client):
    selected = provider()
    if selected == 'qdrant':
        return QdrantStore(client)
    if selected in ('milvus', 'zilliz'):
        from .milvus import MilvusStore
        return MilvusStore(client, cloud=selected == 'zilliz')
    if selected in ('neon', 'supabase', 'pgvector'):
        from .postgres import PgVectorStore
        return PgVectorStore(selected)
    raise ValueError('Select a vector provider first')
