"""한 번에 녹음한 에이전트 내레이션 → 장면별 오디오.
규칙: 원고 한 문장 안의 쉼 → 0.3초, 문장과 문장 사이 → 1.0초 (숨소리 포함 쉼 전체 기준).
장면 경계(문장 경계 중 장면이 바뀌는 곳)에서 자르고 양 끝 0.1초만 남김."""
import json, subprocess, numpy as np
SR=48000; HOP=480  # 10ms
R="/workspace/sejong/recordings/agent"
TH=-45.0; BREATH_MAX=-26.0; BREATH_LEN=1.0; MINPAUSE=0.12
IN_T=0.3; BETWEEN_T=1.0; EDGE=0.10
b=subprocess.run(["ffmpeg","-v","error","-i",f"{R}/agent_full.m4a","-f","s16le","-ac","1","-ar",str(SR),"-"],capture_output=True,check=True).stdout
A=np.frombuffer(b,np.int16).astype(np.float32)/32768
n=len(A)//HOP; db=20*np.log10(np.sqrt((A[:n*HOP].reshape(n,HOP)**2).mean(1))+1e-9)
sil=db<=TH
WD=json.load(open(f"{R}/work/sentences.json"))["words"]; merged=[]
# 짧고 약한 소리(숨소리 등)가 쉼 사이에 끼면 쉼으로 본다
k=0
while k<n:
    if not sil[k]:
        j=k
        while j<n and not sil[j]: j+=1
        t0,t1=k*HOP/SR,j*HOP/SR
        isword=any(min(t1,w["e"])-max(t0,w["s"])>0.5*(w["e"]-w["s"]) for w in WD if w["e"]>t0-1 and w["s"]<t1+1)
        if 0<k and j<n and (t1-t0)<=BREATH_LEN and db[k:j].max()<BREATH_MAX and not isword: sil[k:j]=True; merged.append((t0,t1))
        k=j
    else: k+=1
runs=[]; k=0
while k<n:
    if sil[k]:
        j=k
        while j<n and sil[j]: j+=1
        runs.append([k*HOP/SR,j*HOP/SR]); k=j
    else: k+=1
D=json.load(open(f"{R}/work/sentences.json")); S=D["sents"]; W=D["words"]
# 문장 경계: 앞 문장 마지막 단어 끝 ~ 바로 다음 단어 시작
bounds=[]
for i in range(len(S)-1):
    e=W[S[i]["w1"]]["e"]; s=W[S[i]["w1"]+1]["s"]
    lo,hi=min(e,s)-0.35,max(e,s)+0.35
    cand=[r for r in runs if r[1]>lo and r[0]<hi]
    if cand:
        r=max(cand,key=lambda r:min(r[1],hi)-max(r[0],lo))
        bounds.append({"i":i,"run":r,"scene_change":S[i]["scene"]!=S[i+1]["scene"]})
    else:
        m=(e+s)/2; bounds.append({"i":i,"run":[m,m],"scene_change":S[i]["scene"]!=S[i+1]["scene"],"inserted":True})
bset={tuple(x["run"]) for x in bounds}
start=max(0,[r for r in runs if r[0]==0][0][1]-EDGE) if runs and runs[0][0]==0 else 0
end_t=len(A)/SR
if runs and abs(runs[-1][1]-end_t)<0.02: end_t=runs[-1][0]+EDGE
# 장면별 조립
scenes={}; cur=S[0]["scene"]; seg_start=start; stats={"in":[], "between":[]}
ops=[]  # (scene, piece) 순서대로
def add(scene,arr):
    scenes.setdefault(scene,[]).append(arr)
pos=seg_start
events=[]
for r in runs:
    if r[1]<=start or r[0]>=end_t: continue
    key=tuple(r)
    if key in bset: events.append(("B",r,[x for x in bounds if tuple(x["run"])==key][0]))
    elif r[1]-r[0]>=MINPAUSE: events.append(("I",r,None))
for x in bounds:
    if x.get("inserted"): events.append(("B",x["run"],x))
events.sort(key=lambda e:e[1][0])
scene_i=0; order=[s["scene"] for s in S]; scene_seq=sorted(set(order))
cur=scene_seq[0]
fade=int(0.01*SR)
def cut(a,b): return A[int(a*SR):int(b*SR)].copy()
for kind,r,info in events:
    a,bb=r; L=bb-a
    if kind=="I":
        if L>IN_T:
            add(cur,cut(pos,a+IN_T/2)); pos=bb-IN_T/2; stats["in"].append((L,IN_T))
        else: stats["in"].append((L,L))
    else:
        if info["scene_change"]:
            add(cur,cut(pos,a+EDGE)); cur=S[info["i"]+1]["scene"]; pos=max(a,bb-EDGE)
            stats["between"].append((L,"scene"))
        elif L>=BETWEEN_T:
            add(cur,cut(pos,a+BETWEEN_T/2)); add(cur,("M",0)); pos=bb-BETWEEN_T/2; stats["between"].append((L,BETWEEN_T))
        else:
            add(cur,cut(pos,a+L/2)); add(cur,("M",int((BETWEEN_T-L)*SR)//2)); add(cur,np.zeros(int((BETWEEN_T-L)*SR),np.float32)); pos=a+L/2
            stats["between"].append((L,BETWEEN_T))
add(cur,cut(pos,end_t))
MARKS={}
def join(parts,sid=None):
    marks=[]
    y=parts[0]
    for p in parts[1:]:
        if isinstance(p,tuple): marks.append(len(y)+p[1]); continue
        if len(y)>fade and len(p)>fade:
            w=np.linspace(0,1,fade,dtype=np.float32)
            y=np.concatenate([y[:-fade],y[-fade:]*(1-w)+p[:fade]*w,p[fade:]])
        else: y=np.concatenate([y,p])
    MARKS[sid]=[round(m/SR,3) for m in marks]  # 장면 오디오 안 '문장 사이 1초 쉼'의 가운데 시각
    return y
info={}
for sid,parts in scenes.items():
    y=join(parts,sid)
    pcm=(np.clip(y,-1,1)*32767).astype(np.int16).tobytes()
    subprocess.run(["ffmpeg","-y","-v","error","-f","s16le","-ar",str(SR),"-ac","1","-i","-",f"{R}/scenes/{sid}_raw.wav"],input=pcm,check=True)
    info[sid]=round(len(y)/SR,2)
ins=[x for x in stats["in"]]; bet=[x for x in stats["between"] if x[1]!="scene"]
print("scenes",info,"total",round(sum(info.values()),1))
print("문장 안 쉼:",len(ins),"개 · 0.3초로 줄인 것",sum(1 for L,t in ins if t==IN_T and L>IN_T),"· 원래 길이 평균 %.2f 최대 %.2f"%(np.mean([L for L,_ in ins]),max(L for L,_ in ins)))
print("문장 사이 쉼:",len(bet),"개 (장면 경계",len(stats['between'])-len(bet),"개 제외) · 원래 길이 최소 %.2f 평균 %.2f 최대 %.2f · 1초보다 짧아 늘린 것 %d"%(min(L for L,_ in bet),np.mean([L for L,_ in bet]),max(L for L,_ in bet),sum(1 for L,_ in bet if L<1)))
print("숨소리 등 쉼에 합친 구간:",len(merged))
print("삽입(경계에 쉼 없음):",sum(1 for x in bounds if x.get('inserted')))
json.dump({sid:{"dur":info[sid],"cuts":MARKS[sid]} for sid in info},open(f"{R}/work/sentence_cuts.json","w"),indent=1)
json.dump({"scenes":info,"in":ins,"between":bet},open(f"{R}/work/pause_stats.json","w"))
