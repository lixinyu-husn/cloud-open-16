import json,urllib.request,gzip,os,time
CID='CC-MAIN-2020-34'
URL="https://data.commoncrawl.org/cc-index/collections/%s/indexes/cluster.idx"%CID
CHUNK=4*1024*1024; TOTAL=200*1024*1024
n=0; ci=0
with gzip.open("CC_SHARD.jsonl.gz","wt",encoding="utf-8",compresslevel=1) as f:
    while ci*CHUNK<TOTAL:
        s=ci*CHUNK; e=s+CHUNK-1
        req=urllib.request.Request(URL,headers={"Range":"bytes=%d-%d"%(s,e),"User-Agent":"quanzhi-v58/1.0"})
        try:
            data=urllib.request.urlopen(req,timeout=60).read()
        except Exception as ex:
            break
        if not data: break
        for raw in data.split(b"\n"):
            p=raw.decode("utf-8","replace").split()
            if len(p)<5: continue
            surt,ts,shard,off,length=p[:5]
            rec=["commoncrawl_index","web_url",surt+"|"+ts,surt,
                 "https://data.commoncrawl.org/cc-index/collections/%s/indexes/"%CID+shard,
                 "%s %s %s %s"%(ts,shard,off,length),p[5] if len(p)>5 else "","","",
                 json.dumps({"cid":CID,"offset":off,"length":length},ensure_ascii=False)]
            f.write(json.dumps(rec,ensure_ascii=False,separators=(",",":"))+"\n")
            n+=1
        if len(data)<CHUNK: break
        ci+=1
print("SHARD_DONE",CID,n,flush=True)
