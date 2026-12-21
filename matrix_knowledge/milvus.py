"""Milvus / Zilliz REST v2. Use the cluster endpoint, not the management API."""
import os
from urllib.parse import urlsplit


class MilvusStore:
    def __init__(self, client, cloud=False):
        self.client = client
        url = os.environ['MILVUS_URL'].rstrip('/')
        parsed = urlsplit(url)
        if (not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
                or parsed.scheme not in ('http', 'https')):
            raise ValueError('Invalid MILVUS_URL')
        self.token = os.getenv('MILVUS_TOKEN')
        if cloud and not self.token:
            raise ValueError('Zilliz requires MILVUS_TOKEN')
        if parsed.scheme != 'https' and (cloud or self.token):
            raise ValueError('Use HTTPS for Zilliz or authenticated Milvus')
        self.endpoint = url + '/v2/vectordb/'
        self.database = os.getenv('MILVUS_DATABASE', 'default')
        self.base = self.endpoint + self.database

    def _call(self, path, **params):
        headers = {'Accept-Type-Allow-Int64': 'true'}
        if self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        r = self.client.post(self.endpoint + path, headers=headers,
                             json=dict(dbName=self.database, **params), follow_redirects=False)
        r.raise_for_status()
        result = r.json()
        if result.get('code') != 0:
            raise RuntimeError(f"Milvus {path} failed with code {result.get('code')}")
        return result.get('data')

    def create_version(self, name, dimensions):
        self._call('collections/create', collectionName=name, dimension=dimensions,
                   metricType='COSINE', autoID=False, primaryFieldName='id',
                   vectorFieldName='vector', params={'consistencyLevel': 'Strong'})

    def upsert(self, name, points):
        result = self._call('entities/upsert', collectionName=name, data=points)
        if result.get('upsertCount') != len(points):
            raise RuntimeError('Incomplete Milvus upsert')

    def query(self, name, vector, limit):
        rows = self._call('entities/search', collectionName=name, data=[vector],
                          annsField='vector', limit=limit, consistencyLevel='Strong')
        return [int(row['id']) for row in rows]

    def delete(self, name, ids):
        if ids:
            self._call('entities/delete', collectionName=name, filter=f'id in {list(map(int, ids))}')

    def describe(self, name):
        return self._call('collections/describe', collectionName=name)

    def health(self):
        self._call('collections/list')
        return True

    def retire_version(self, name):
        self._call('collections/drop', collectionName=name)
