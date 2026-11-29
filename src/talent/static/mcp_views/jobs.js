/* Jobs view: list_jobs (a row per job; a row opens it) and job_pipeline (one job). A job has two parts:
   Applicants, a timeline (stages across: Screening, Interviewing, Offer, Hired; time down from the day the job opened
   to a dashed Today line, with what is booked below it), and Job info (the facts and the description).
   The server puts each mark on its column (timeline.people[].marks[].col); people who left are drawn as an X. */
const JS={sel:null,pane:"app",dim:new Set()};
const AX=56,TOP=34;  // the date axis on the left, the stage names on top
function plural(n,w){return n+" "+w+(n===1?"":"s")}
function stageOut(n){return/^(reject|declin|withdr|not a fit|out|client passed|passed)/i.test(String(n))}
function stageDone(n){return/^(hired|placed|started|accepted)/i.test(String(n))}
function dayOf(iso){const d=parseD(iso);return d?Math.floor(d.getTime()/864e5):null}
function dateText(dayNum){const d=new Date(dayNum*864e5+432e5);try{return d.toLocaleDateString(undefined,{month:"short",day:"numeric",timeZone:"UTC"})}catch(e){return d.toDateString()}}
function summaryOf(j){
 if(Array.isArray(j.stages_in))return j.stages_in;
 return Object.entries(j.stage_counts||{}).filter(([k,n])=>n>0&&!stageOut(k)&&!stageDone(k)).reverse().map(([k,n])=>n+" "+k).join(" \u00b7 ")}
function colX(s,off,n){return"calc("+AX+"px + (100% - "+AX+"px) * "+((s+0.5)/n).toFixed(4)+(off?" + "+off+"px":"")+")"}
function nowText(p){const d=daysSince(p.since);
 if(p.out)return p.stage+(p.since?" "+dateText(dayOf(p.since)):"");
 if(!(p.marks||[]).length&&!p.hired)return p.stage+", no interviews yet";
 return p.stage+(d!=null?", "+plural(d,"day"):"")}

/* the timeline: one bar per column, one mark per interview, offer or hire */
function timeline(job,tl){
 const cols=tl.columns||["Screening","Interviewing","Offer","Hired"];const people=tl.people||[];
 const wrap=el("div",{});
 if(!people.length){wrap.append(emptyState("Nobody is in this job yet."));return wrap}
 const today=dayOf(new Date().toISOString());
 const marks=[];people.forEach((p,k)=>(p.marks||[]).forEach(m=>{const d=dayOf(m.at);if(d!=null)marks.push({p,k,m,d})}));
 const opened=dayOf(tl.opened_at);
 const start=Math.min(...[opened,today,...marks.map(x=>x.d)].filter(x=>x!=null));
 const end=Math.max(today,...marks.map(x=>x.d))+2;
 const span=Math.max(7,end-start);
 const per=Math.max(3,Math.min(16,(640-TOP-24)/span));
 const H=Math.round(TOP+span*per+24);
 const y=d=>Math.round(TOP+12+(d-start)*per);
 const box=el("div",{class:"tl",style:"height:"+H+"px",role:"img","aria-label":(job.title||"This job")+": when each person interviewed, by stage"});
 const nowF=Date.now()/864e5;
 box.append(el("div",{class:"soon",style:"top:"+y(nowF)+"px"}));
 let step=7;while(span/step>8)step+=7;
 for(let d=start;d<=end;d+=step)box.append(el("div",{class:"tick",style:"top:"+y(d)+"px"},el("span",{},dateText(d))));
 cols.forEach((c,s)=>box.append(el("div",{class:"bar",style:"left:"+colX(s,0,cols.length)}),el("div",{class:"head",style:"left:"+colX(s,0,cols.length)},c)));
 box.append(el("div",{class:"today",style:"top:"+y(nowF)+"px"},el("span",{},"Today, "+dateText(today))));
 const placed={};
 for(const x of marks.sort((a,b)=>a.d-b.d||a.k-b.k)){const s=Math.max(0,Math.min(cols.length-1,x.m.col|0));
  const yy=y(new Date(x.m.at).getTime()/864e5);const near=(placed[s]=placed[s]||[]).filter(v=>Math.abs(v-yy)<24).length;placed[s].push(yy);
  const off=near?(near%2?1:-1)*Math.ceil(near/2)*18:0;
  const dim=JS.dim.has(job.id+":"+x.p.candidate_id)?" dim":"";
  const title=x.p.name+": "+x.m.what+", "+dateText(x.d)+(x.m.upcoming?" (booked)":"");
  const style="--c:"+pColor(null,x.k)+";left:"+colX(s,off,cols.length)+";top:"+yy+"px";
  box.append(x.p.out?el("span",{class:"xm"+dim,style,title},"\u2715",el("small",{},initials(x.p.name))):el("span",{class:"ini dot"+(x.m.upcoming?" ahead":"")+dim,style,title},initials(x.p.name)))}
 wrap.append(box);
 /* the same marks for screen readers, in time order */
 wrap.append(el("ul",{class:"sr"},marks.map(x=>el("li",{},x.p.name+(x.p.out?" (left)":"")+": "+x.m.what+", "+dateText(x.d)+", "+cols[Math.max(0,Math.min(cols.length-1,x.m.col|0))]))));
 const list=el("div",{class:"who-list",role:"group","aria-label":"Gray out a person"});
 people.forEach((p,k)=>{const key=job.id+":"+p.candidate_id;
  const b=el("button",{type:"button","aria-pressed":JS.dim.has(key)?"true":"false",title:nowText(p)},
   p.out?el("span",{class:"xi",style:"--c:"+pColor(null,k),"aria-hidden":"true"},"\u2715"):el("span",{class:"ini xs",style:"--c:"+pColor(null,k),"aria-hidden":"true"},initials(p.name)),
   p.name,el("span",{class:"muted"}," \u00b7 "+nowText(p)));
  b.addEventListener("click",()=>{if(JS.dim.has(key))JS.dim.delete(key);else JS.dim.add(key);redraw(".who-list button:nth-child("+(k+1)+")")});
  list.append(b)});
 wrap.append(list);
 if(tl.more)wrap.append(el("p",{class:"m"},plural(tl.more,"more person")+" not shown."));
 return wrap}
function jobInfo(j){
 const wrap=el("div",{});const facts=el("dl",{class:"facts2",style:"margin-top:0"});
 const fact=(k,v)=>{if(v==null||v==="")return;facts.append(el("dt",{},k),el("dd",{},v))};
 fact("Company",j.company);fact("Location",j.location);fact("Openings",j.openings!=null?String(j.openings):null);
 fact("Hiring manager",j.hiring_manager);fact("Opened",j.created_at?shortDay(j.created_at):null);
 const st=String(j.status||"open");fact("Status",el("span",{class:"badge"+(st==="open"?" ok":"")},st.charAt(0).toUpperCase()+st.slice(1).replace("_"," ")));
 wrap.append(facts);
 if(j.description)wrap.append(el("div",{class:"label"},"Job description"),el("div",{class:"paper",style:"white-space:pre-line"},j.description));
 return wrap}
function detail(j,tl,titled){
 const box=el("section",{class:"jobpane","aria-label":j.title||"Job"});
 const nav=el("nav",{class:"seg","aria-label":"Job"});
 for(const[k,l]of[["app","Applicants"],["info","Job info"]]){const b=el("button",{type:"button","aria-current":JS.pane===k?"true":null,"data-pane":k},l);
  b.addEventListener("click",()=>{if(JS.pane===k)return;JS.pane=k;redraw('.jobpane .seg button[data-pane="'+k+'"]')});nav.append(b)}
 box.append(el("div",{class:"panehead"},titled?el("strong",{},j.title):null,nav));
 box.append(JS.pane==="info"?jobInfo(j):timeline(j,tl||{}));
 return box}
let LAST=null;
function redraw(focusSel){if(!LAST)return;const m=document.getElementById("main");m.replaceChildren(draw(LAST));
 if(focusSel){const f=m.querySelector(focusSel);if(f)f.focus()}}
function draw(d){
 const wrap=el("div",{});
 if(d.job&&!Array.isArray(d.jobs)){  // job_pipeline: one job
  const j=d.job;
  wrap.append(header({title:j.title+(j.company?" \u00b7 "+j.company:""),count:d.headline||null,appUrl:d.app_url}));
  wrap.append(detail(j,d.timeline,false));return wrap}
 const jobs=d.jobs||[];const open=jobs.filter(j=>(j.status||"open")==="open").length;
 wrap.append(header({title:"Jobs",count:jobs.length?(open===jobs.length?open+" open":plural(jobs.length,"job")+", "+open+" open"):null,appUrl:d.app_url}));
 if(!jobs.length){wrap.append(emptyState("No jobs here yet."));return wrap}
 if(JS.sel==null||!jobs.some(j=>j.id===JS.sel))JS.sel=jobs[0].id;
 const list=el("ul",{class:"rowlist","aria-label":"Jobs"});
 for(const j of jobs){const on=j.id===JS.sel;const sum=summaryOf(j);
  const b=el("button",{class:"row",type:"button","aria-expanded":on?"true":"false","data-job":j.id},
   el("span",{},el("span",{class:"t"},j.title),j.company?el("span",{class:"m"}," \u00b7 "+j.company):null,sum?el("span",{class:"m",style:"display:block"},sum):null),
   el("span",{class:"badge"},(j.active_count||0)+" active"));
  b.addEventListener("click",()=>{if(JS.sel===j.id)return;JS.sel=j.id;JS.pane="app";redraw('.rowlist button[data-job="'+j.id+'"]')});
  list.append(el("li",{},b))}
 wrap.append(list);
 const j=jobs.find(x=>x.id===JS.sel);
 wrap.append(detail(j,j.timeline,true));
 return wrap}
function render(d){if(!REFRESHING){JS.pane="app"}LAST=d;return draw(d)}
