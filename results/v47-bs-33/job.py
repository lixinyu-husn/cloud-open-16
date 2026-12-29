import json,urllib.request,urllib.parse,re
h={"User-Agent":"Mozilla/5.0","Referer":"https://www.bilibili.com/","Origin":"https://www.bilibili.com"}
u="https://api.bilibili.com/x/web-interface/search/type?"+urllib.parse.urlencode({"search_type":"video","keyword":"机器学习","page":1})
d=json.loads(urllib.request.urlopen(urllib.request.Request(u,headers=h),timeout=12).read().decode())
r=[{"id":v["bvid"],"title":re.sub("<[^>]+>","",v.get("title","")),"author":v.get("author"),"duration":v.get("duration")} for v in ((d.get("data") or {}).get("result") or []) if v.get("bvid")]
json.dump({"lane":33,"kw":"机器学习","count":len(r),"items":r},open("BLINDSPOT_SHARD.json","w"),ensure_ascii=False)
