"""Public data only. Build each snapshot before replacing the active index."""
import hashlib
import logging
import os
import re
import tarfile
import tempfile
import textwrap
import zlib
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin, quote
from xml.etree import ElementTree

import httpx

from .providers import describe
from .chunker import MAX_FILE_BYTES

log = logging.getLogger('matrix_knowledge')
TOO_LARGE = f'larger than {MAX_FILE_BYTES//1024} KiB'
WANTED = re.compile(r'(?i)\.(mdx?|rst|txt|py|js|jsx|tsx?|go|rs|java|sh|toml|ya?ml|css|html|sql|cpp|rb)$'
                    r'|(?:^|/)(README|Makefile|Dockerfile)$')
UNWANTED = re.compile(r'(^|/)(vendor|node_modules|dist|build|\.env[^/]*)(/|$)|\.min\.')


@dataclass(frozen=True)
class Skip:
    """Yielded in place of text when a document exists but could not be indexed.

    A plain Skip drops the document from the index and reports why.
    keep retains the previously indexed version, for failures that may pass.
    tree extends keep to every document below the URL, such as one repository.
    """
    reason: str
    keep: bool = False
    tree: bool = False


class Rejected(ValueError):
    """A download that this crawler refuses, such as another host or an oversized file."""


class Unavailable(Exception):
    """A dependency failed in a way that may pass on the next run."""


def download(client,url,limit,fp,hops=0):
    with client.stream('GET',url) as r:
        if r.is_redirect and hops<5:
            target = urljoin(url,r.headers['location'])
            if urlsplit(target).scheme=='https' and urlsplit(target).netloc==urlsplit(url).netloc:
                return download(client,target,limit,fp,hops+1)
        r.raise_for_status()
        for block in r.iter_bytes(65536):
            if fp.tell()+len(block)>limit:
                raise Rejected('Download too large')
            fp.write(block)
    fp.seek(0)


def repositories(client, owner):
    """Public repositories of each owner, or single repositories given as owner/name."""
    for target in owner.split(','):
        if re.fullmatch(r'[\w-]+/[\w.-]+', target) and not target.endswith(('/.','/..')):
            r = client.get('https://api.github.com/repos/'+target)
            r.raise_for_status()
            yield from repository(client, r.json())
            continue
        if not re.fullmatch(r'[\w-]+', target):
            raise ValueError('Invalid GitHub owner or repository: '+target)
        page = 1
        while True:
            # Anonymous requests ensure even a maintainer cannot expose private repos.
            r = client.get(f'https://api.github.com/users/{target}/repos',
                           params=dict(per_page=100,page=page,type='owner'))
            r.raise_for_status()
            batch = r.json()
            for item in batch:
                # Forks mostly repeat upstream text. Add one explicitly as owner/name.
                if not item.get('fork'):
                    yield from repository(client, item)
            if len(batch)<100:
                break
            page += 1


def repository(client, item):
    if item.get('visibility')!='public' or item.get('private',True):
        return
    name = item['full_name']
    base = 'https://github.com/'+name
    yield name,base,item.get('description') or name
    if not item['size']:
        return
    ref = quote(item['default_branch'],safe='/')
    try:
        with tempfile.TemporaryFile() as fp:
            download(client,f'https://codeload.github.com/{name}/tar.gz/refs/heads/{ref}',
                     int(os.getenv('ARCHIVE_MB','256'))*1024**2,fp)
            with tarfile.open(fileobj=fp,mode='r|gz') as archive:
                for member in archive:
                    path = member.name.partition('/')[2]
                    if not member.isfile() or not WANTED.search(path) or UNWANTED.search(path):
                        continue
                    url = base+'/blob/'+ref+'/'+quote(path)
                    if member.size>MAX_FILE_BYTES:
                        yield name+'/'+path,url,Skip(TOO_LARGE)
                        continue
                    body = archive.extractfile(member).read().decode(errors='replace')
                    yield name+'/'+path,url,body
    except (httpx.HTTPError,tarfile.TarError,EOFError,Rejected) as error:
        # One unreachable or oversized repository must not empty the rest of the collection.
        yield name,base,Skip(f'archive not read, {type(error).__name__}: {error}',keep=True,tree=True)


VOID = {'area','base','br','col','embed','hr','img','input','link','meta','source','track','wbr'}
HIDDEN = {'script','style','nav','footer','noscript','svg','template'}


class Page(HTMLParser):
    """Visible text, title and images. Tracks open elements to survive missing end tags."""
    def __init__(self):
        super().__init__()
        self.open = []
        self.hidden = 0
        self.words = []
        self.images = []
        self.heading = []
        self.titled = False

    @property
    def title(self):
        return ' '.join(' '.join(self.heading).split())[:200]

    def handle_starttag(self,tag,attrs):
        if tag=='img' and not self.hidden:
            info = dict(attrs)
            self.images.append((info.get('src'),info.get('alt')))
        if tag in VOID:
            return
        if tag=='main':
            # Main content never belongs to navigation. An unclosed nav would hide the page.
            self.open = [t for t in self.open if t not in ('nav','footer')]
            self.hidden = sum(t in HIDDEN for t in self.open)
        self.open.append(tag)
        self.hidden += tag in HIDDEN

    def handle_endtag(self,tag):
        if tag not in self.open:
            return
        if tag=='title':
            self.titled = True
        while True:
            closed = self.open.pop()
            self.hidden -= closed in HIDDEN
            if closed==tag:
                break

    def handle_data(self,data):
        if self.hidden:
            return
        if self.open and self.open[-1]=='title':
            if not self.titled:
                self.heading.append(data)
        else:
            self.words.append(data.strip())


def inflate(data, limit=64*1024**2):
    """Sitemaps are often served as .xml.gz files."""
    if data[:2]!=b'\x1f\x8b':
        return data
    engine = zlib.decompressobj(31)
    text = engine.decompress(data,limit)
    if engine.unconsumed_tail:
        raise Rejected('Sitemap too large')
    return text


def pages(client, site, single=False, captions=None):
    """Pages of one HTTPS host. captions maps model and image hash to earlier descriptions."""
    captions = {} if captions is None else captions
    model = os.getenv("VISION_MODEL")
    seen = set()
    described = {}

    def fetch(url):
        parsed = urlsplit(url)
        if parsed.scheme!='https' or parsed.netloc!=urlsplit(site).netloc or '\\' in url:
            raise Rejected('Outside configured site')
        with tempfile.TemporaryFile() as fp:
            download(client,url,8000000,fp)
            return fp.read()

    def caption(image):
        if image in described:
            return described[image]
        try:
            data = fetch(image)
        except (httpx.HTTPError,Rejected) as error:
            # Broken image links are common and say nothing about the page text.
            log.warning('Image %s not described: %s',image,error)
            described[image] = None
            return None
        key = model+':'+hashlib.sha256(data).hexdigest()
        if key not in captions:
            try:
                captions[key] = describe(client,data,model)
            except (httpx.HTTPError,KeyError,IndexError,TypeError,ValueError) as error:
                raise Unavailable(f'vision provider failed, {type(error).__name__}: {error}') from error
        described[image] = captions[key]
        return described[image]

    def crawl(url):
        if url in seen:
            return
        seen.add(url)
        root = ElementTree.fromstring(inflate(fetch(url)))
        for node in root:
            loc = (node.findtext('{*}loc') or '').strip()
            if not loc or loc in seen:
                continue
            if root.tag.endswith('sitemapindex'):
                yield from crawl(loc)
            else:
                seen.add(loc)
                yield from load(loc)

    def load(loc):
        """One failing page is reported and skipped. It does not abort the other pages."""
        try:
            return extract(loc)
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            skip = Skip(f'HTTP {code}',keep=code>=400 and code not in (404,410))
        except httpx.HTTPError as error:
            skip = Skip(f'{type(error).__name__}: {error}',keep=True)
        except Unavailable as error:
            skip = Skip(str(error),keep=True)
        except Rejected as error:
            skip = Skip(str(error))
        return [(urlsplit(loc).path,loc,skip)]

    def extract(loc):
        page = Page()
        page.feed(fetch(loc).decode(errors='replace'))
        page.close()
        for src, alt in page.images:
            if alt:
                page.words.append('Image alt: '+alt)
            if not src or not model:
                continue
            image = urljoin(loc, src).split('#')[0]
            parsed = urlsplit(image)
            if parsed.scheme!='https' or parsed.netloc!=urlsplit(site).netloc:
                continue
            text = caption(image)
            if text:
                page.words.append(f'AI image description ({model}, {image}): '+text)
        body = textwrap.fill(' '.join(page.words),100)
        title = page.title or urlsplit(loc).path
        return [(title,loc+(f"#part-{pos}" if pos else ""),body[pos:pos+60000])
                for pos in range(0,max(len(body),1),60000)]

    if single:
        yield from load(site)
    else:
        yield from crawl(site+'/sitemap.xml')
