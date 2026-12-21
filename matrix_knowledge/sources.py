"""Public data only. Build each snapshot before replacing the active index."""
import os, re, tarfile, tempfile, textwrap
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin, quote
from xml.etree import ElementTree
import httpx
from .providers import describe
from .chunker import MAX_FILE_BYTES

def download(client,url,limit,fp,hops=0):
    with client.stream('GET',url) as r:
        if r.is_redirect and hops<5:
            target = urljoin(url,r.headers['location'])
            if urlsplit(target).scheme=='https' and urlsplit(target).netloc==urlsplit(url).netloc:
                return download(client,target,limit,fp,hops+1)
        r.raise_for_status()
        for block in r.iter_bytes(65536):
            if fp.tell()+len(block)>limit:
                raise ValueError('Download too large')
            fp.write(block)
    fp.seek(0)


def repositories(client, owner):
    for owner in owner.split(','):
        if not re.fullmatch(r'[\w-]+', owner):
            raise ValueError(owner)
        page = 1
        while True:
            # Anonymous requests ensure even a maintainer cannot expose private repos.
            r = client.get(f'https://api.github.com/users/{owner}/repos',
                           params=dict(per_page=100,page=page,type='owner'))
            r.raise_for_status()
            batch = r.json()
            for item in batch:
                if item.get('visibility')!='public' or item.get('private',True):
                    continue
                name = item['full_name']
                base = 'https://github.com/'+name
                yield name,base,item.get('description') or name
                if not item['size']:
                    continue
                ref = quote(item['default_branch'],safe='/')
                with tempfile.TemporaryFile() as fp:
                    download(client,f'https://codeload.github.com/{name}/tar.gz/refs/heads/{ref}',
                             int(os.getenv('ARCHIVE_MB','256'))*1024**2,fp)
                    with tarfile.open(fileobj=fp,mode='r|gz') as archive:
                        for member in archive:
                            path = member.name.partition('/')[2]
                            if not member.isfile() or member.size>MAX_FILE_BYTES:
                                continue
                            if not re.search(r'(?i)\.(mdx?|rst|txt|py|js|jsx|tsx?|go|rs|java|sh|toml|ya?ml|css|html|sql|cpp|rb)$|(?:^|/)(README|Makefile|Dockerfile)$',path):
                                continue
                            if re.search(r'(^|/)(vendor|node_modules|dist|build|\.env[^/]*)(/|$)|\.min\.',path):
                                continue
                            body = archive.extractfile(member).read().decode(errors='replace')
                            yield name+'/'+path,base+'/blob/'+ref+'/'+quote(path),body
            if len(batch)<100:
                break
            page += 1


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.words = []
        self.images = []

    def handle_starttag(self,tag,attrs):
        if tag=='img' and not self.skip:
            info = dict(attrs)
            self.images.append((info.get('src'),info.get('alt')))
        if tag in ('script','style','nav','footer','noscript','svg'):
            self.skip += 1

    def handle_endtag(self,tag):
        if tag in ('script','style','nav','footer','noscript','svg'):
            self.skip = max(0,self.skip-1)

    def handle_data(self,data):
        if not self.skip:
            self.words.append(data.strip())


def pages(client, site, single=False):
    captions = {}
    model = os.getenv("VISION_MODEL")
    seen = set()

    def fetch(url):
        parsed = urlsplit(url)
        if parsed.scheme!='https' or parsed.netloc!=urlsplit(site).netloc or '\\' in url:
            raise ValueError('Outside configured site')
        with tempfile.TemporaryFile() as fp:
            download(client,url,8000000,fp)
            return fp.read()

    def crawl(url):
        if url in seen:
            return
        seen.add(url)
        root = ElementTree.fromstring(fetch(url))
        for node in root:
            loc = node.findtext('{*}loc')
            if not loc or loc in seen:
                continue
            if root.tag.endswith('sitemapindex'):
                yield from crawl(loc)
            else:
                seen.add(loc)
                yield from extract(loc)

    def extract(loc):
        page = Page()
        page.feed(fetch(loc).decode(errors='replace'))
        for src, alt in page.images:
            if alt:
                page.words.append('Image alt: '+alt)
            if not src or not model:
                continue
            image = urljoin(loc, src).split('#')[0]
            parsed = urlsplit(image)
            if parsed.scheme!='https' or parsed.netloc!=urlsplit(site).netloc:
                continue
            if image not in captions:
                captions[image] = describe(client, fetch(image), model)
            if captions[image]:
                page.words.append(f'AI image description ({model}, {image}): '+captions[image])
        body = textwrap.fill(' '.join(page.words),100)
        for pos in range(0,len(body),60000):
            yield urlsplit(loc).path,loc+(f"#part-{pos}" if pos else ""),body[pos:pos+60000]
    if single:
        yield from extract(site)
    else:
        yield from crawl(site+'/sitemap.xml')
