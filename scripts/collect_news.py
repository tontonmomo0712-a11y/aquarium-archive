"""Collect dated public aquarium announcements from approved official websites.
Only explicit publication dates are accepted. Preserve previous entries on failure.
"""
import datetime as dt
import hashlib, json, re, time, urllib.request, urllib.parse, urllib.robotparser
from pathlib import Path
from html.parser import HTMLParser
from xml.etree import ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data'/'news-auto.json'
SOURCES=json.loads((ROOT/'data'/'news-sources.json').read_text(encoding='utf-8'))
UA='AquariumArchiveNews/1.0 (+https://github.com/tontonmomo0712-a11y/aquarium-archive)'
TODAY=dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
DATE=re.compile(r'(?<!\d)(20\d{2})[-./年](\d{1,2})[-./月](\d{1,2})(?:日)?(?!\d)')
NEWS=re.compile(r'news|press|release|topics|information|event|お知らせ|新着|ニュース|イベント|プレスリリース',re.I)
BORING=re.compile(r'^(詳細|詳しくはこちら|もっと見る|一覧|ホーム|トップ|次へ|前へ|ニュース|新着情報|お知らせ|イベント|プレスリリース|こちら|more|read more|news|event|HOME)$',re.I)
def clean(s): return re.sub(r'\s+',' ',s or '').strip()
def day(s):
    m=DATE.search(s or '')
    if not m:return ''
    try:
        d=dt.date(*map(int,m.groups()))
        return d.isoformat() if TODAY-dt.timedelta(days=120)<=d<=TODAY else ''
    except ValueError:return ''
def origin(u):return urllib.parse.urlsplit(u).hostname
def same(a,b):return (origin(a) or '').removeprefix('www.')==(origin(b) or '').removeprefix('www.')
def fetch(url):
    if urllib.parse.urlsplit(url).scheme not in ('https','http'):raise ValueError('scheme')
    req=urllib.request.Request(url,headers={'User-Agent':UA,'Accept':'text/html, application/rss+xml, application/atom+xml, application/xml;q=0.9'})
    with urllib.request.urlopen(req,timeout=12) as r:
        if not same(url,r.geturl()):raise ValueError('cross-domain redirect')
        data=r.read(2_000_000)
        enc=r.headers.get_content_charset() or 'utf-8'
        return data.decode(enc,errors='replace'),r.geturl()
class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.links=[];self.feeds=[];self.a=None;self.skip=0
    def handle_starttag(self,tag,attrs):
        d=dict(attrs)
        if tag in ('script','style'):self.skip+=1
        if tag=='link' and ('rss' in d.get('type','') or 'atom' in d.get('type','')):self.feeds.append(d.get('href',''))
        if tag=='a' and d.get('href'):self.a=[d['href'],[]]
    def handle_endtag(self,tag):
        if tag in ('script','style'):self.skip=max(0,self.skip-1)
        if tag=='a' and self.a:self.links.append((self.a[0],clean(' '.join(self.a[1]))));self.a=None
    def handle_data(self,data):
        if self.a and not self.skip:self.a[1].append(data)
def category(t):
    if re.search(r'休館|休止|営業時間|中止|臨時|営業変更',t):return '営業・重要情報'
    if re.search(r'繁殖|研究|保全|新種|論文',t):return '研究・保全'
    if re.search(r'誕生|死亡|永眠|搬入|愛称|仲間入り',t):return '生き物ニュース'
    if re.search(r'特別展|企画展|特別展示',t):return '特別展'
    if re.search(r'イベント|開催|クリスマス|ツアー|体験|募集|ワークショップ',t):return 'イベント'
    if re.search(r'展示|公開|水槽',t):return '展示情報'
    return '新着情報'
def article(a,url,title,date):
    title=clean(DATE.sub('',title)).strip(' ｜|・-')
    if len(title)<6 or len(title)>180 or BORING.fullmatch(title) or not date:return None
    url=urllib.parse.urldefrag(url)[0]
    return {'id':'auto-'+hashlib.sha256((a['id']+url+title).encode()).hexdigest()[:20],'a':a['id'],'type':category(title),'date':date,'start':'','end':'','when':'','title':title,'body':'公式サイトの一覧・フィードで日付付きの情報を検出しました。掲載日・詳細・開催日程は原文をご確認ください。','url':url,'source':'公式サイト（自動収集）'}
def feeds(text,url,a):
    try:root=ET.fromstring(text)
    except ET.ParseError:return []
    if root.tag.split('}')[-1] not in ('rss','feed','RDF'):return []
    out=[]
    for e in root.iter():
        if e.tag.split('}')[-1] not in ('item','entry'):continue
        children={c.tag.split('}')[-1]:c for c in e}
        def val(k):
            c=children.get(k)
            return clean(''.join(c.itertext())) if c is not None else ''
        l=children.get('link')
        href=urllib.parse.urljoin(url,(l.get('href') or val('link')) if l is not None else '')
        date=day(val('pubDate') or val('published') or val('date'))
        if not date:
            try:
                from email.utils import parsedate_to_datetime
                d=parsedate_to_datetime(val('pubDate')).date()
                date=d.isoformat() if TODAY-dt.timedelta(days=120)<=d<=TODAY else ''
            except Exception:pass
        if same(a['url'],href):
            item=article(a,href,val('title'),date)
            if item:out.append(item)
    return out
def scan(a):
    url=a['url'];out=[];seen=set();queue=[url]
    robot=urllib.robotparser.RobotFileParser()
    try:
        parts=urllib.parse.urlsplit(url);robot.set_url(parts.scheme+'://'+parts.netloc+'/robots.txt')
        try:
            data,_=fetch(robot.url);robot.parse(data.splitlines())
        except urllib.error.HTTPError as e:
            if e.code not in (404,410):raise
            robot.parse([])
        for _ in range(4):
            if not queue:break
            u=queue.pop(0)
            if u in seen or not same(url,u):continue
            seen.add(u)
            if not robot.can_fetch(UA,u):continue
            data,u=fetch(u);out.extend(feeds(data,u,a))
            p=Page();p.feed(data)
            for raw in p.feeds:
                nexturl=urllib.parse.urljoin(u,raw)
                if same(url,nexturl) and nexturl not in seen:queue.insert(0,nexturl)
            candidates=[]
            for href,title in p.links:
                h=urllib.parse.urldefrag(urllib.parse.urljoin(u,href))[0]
                if not same(url,h) or urllib.parse.urlsplit(h).scheme not in ('http','https'):continue
                # Dated text inside article anchors only; never infer date from current day or listing page.
                date=day(title) if DATE.match(title) else ''
                if date and NEWS.search(h+' '+u):
                    item=article(a,h,title,date)
                    if item:out.append(item)
                if NEWS.search(title) and len(title)<=30 and h not in seen and not date:candidates.append(h)
            for h in candidates[:4]:
                if h not in queue:queue.append(h)
            time.sleep(.5)
        return out,{'id':a['id'],'status':'checked' if seen else 'blocked','count':len(out)}
    except Exception as e:
        return out,{'id':a['id'],'status':'failed','count':len(out),'reason':str(e)[:120]}
def main():
    old={}
    try:old=json.loads(OUT.read_text(encoding='utf-8'))
    except (OSError,ValueError):pass
    items={i['id']:i for i in old.get('items',[]) if day(i.get('date',''))}
    status=[]
    with ThreadPoolExecutor(max_workers=5) as pool:
        for found,info in pool.map(scan,SOURCES):
            status.append(info)
            for item in found:items[item['id']]=item
    final=sorted(items.values(),key=lambda x:(x['date'],x['id']),reverse=True)[:1500]
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps({'checked':TODAY.isoformat(),'items':final,'sources':status},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('sources',len(status),'items',len(final),'failures',sum(s['status']=='failed' for s in status))
if __name__=='__main__':main()
