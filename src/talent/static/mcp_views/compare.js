/* Compare view: compare_candidates (two to six people side by side) and compare_finalists (a job's finalists, with
   their interviews, verdicts and feedback owed, and Make an offer / Pass). One table: people are columns. DOM calls only.
   Also loaded inside the People view (its Compare button), where people.js's render wins and calls renderCompare. */
let CMP_BACK=null;
/* the picks the server echoes, as the same list the People view keeps: [{skill, color}] */
function cmpPicks(d){const st={};hlSeed(st,d);return hlList(st)}
function cmpChip(text,picks,extra,saved){const k=skillKey(text);const i=picks.findIndex(x=>!hlIsTitle(x)&&x.skill===k);const h=i>=0?picks[i]:null;
 const hint=saved&&saved.length?"saved as "+saved.join(", "):null;  // a merged skill is shown under the name you kept: say how this person saved it
 return el("span",{class:"chip"+(h?" hl":""),"data-hl":h?h.color:null,title:hint,"aria-label":h?text+", highlighted "+h.color+", pick "+(i+1)+(hint?", "+hint:""):null},text,hint&&!h?el("span",{class:"sr"}," ("+hint+")"):null,extra||null)}
function savedAs(p,t){const m=p&&p.saved_as;return m&&Object.prototype.hasOwnProperty.call(m,t)?m[t]:null}
function none(t){return el("span",{class:"muted"},t||"None")}
function plural(n,w){return n+" "+w+(n===1?"":"s")}
function isFinal(d){return!!(d.job&&(d.people||[]).some(p=>p.candidate_id!=null))||(!!d.job&&!(d.people||[]).length)}
function pid(p){return p.id!=null?p.id:p.candidate_id}
function cmpSkills(d,p,picks){picks=picks||[];
 const low=x=>String(x).toLowerCase();
 const shared=new Set((d.shared_skills||[]).map(low));
 const mine=p.tags||[];
 const groups=[["only","Only them",(p.only_them||[]).map(t=>({t}))],
  ["shared","Shared",mine.filter(t=>shared.has(low(t))).map(t=>({t}))],
  ["some","Some of them",(p.some_of_them||[]).map(x=>({t:x.skill,n:x.count,of:x.of}))]];
 const box=el("div",{});
 for(const[k,label,list]of groups){if(!list.length)continue;
  box.append(el("div",{class:"cmp-group","data-group":k},el("span",{class:"cmp-label"},label),
   el("span",{class:"chips"},list.map(c=>el("span",{class:"cmpskill"},cmpChip(c.t,picks,null,savedAs(p,c.t)),c.n?el("span",{class:"m"}," "+c.n+" of "+c.of):null)))))}
 return box.childNodes.length?box:none("No skills saved")}
function sessions(p){const ivs=p.interviews||[];const done=ivs.filter(i=>!i.upcoming).length;
 const left=p.still_to_come!=null?p.still_to_come:ivs.filter(i=>i.upcoming).length;return{done,left}}
/* the rows: [label, cell(p)]; a job's finalists add Interviews, Verdicts and Feedback owed */
function cmpRows(d,picks,fin){
 const gone=new Set(d.rows_empty||[]);
 const rows=[["title","Role",p=>{const t=p.title||p.current_title,c=p.company||p.current_company;const r=role(t,c);if(!r)return none("Not saved");
   const i=t?picks.findIndex(x=>x.skill===hlKey(t,true)):-1;const h=i>=0?picks[i]:null;
   return h?el("span",{},el("span",{class:"chip hl","data-hl":h.color,"aria-label":hlText(h)+", highlighted "+h.color+", pick "+(i+1)},t),c?" at "+c:""):r}],
  ["location","Location",p=>p.location||none("Not saved")]];
 if(!fin)rows.push(["years","Experience",p=>p.years_text||none("No work dates saved")],["skills","Skills",p=>cmpSkills(d,p,picks)],
  ["jobs","Stage",p=>{const js=p.jobs||[];if(!js.length)return none("Not in any job");
   return el("ul",{class:"plain"},js.map(j=>el("li",{},j.stage+" \u00b7 ",j.app_url?linkBtn(j.app_url,j.job,"Open the pipeline for "+j.job):j.job)))}],
  ["contacted","Last contacted",p=>p.last_contacted_at?dateEl(p.last_contacted_at):none("Never")]);
 else rows.push(["stage","Stage",p=>p.stage+(p.days_in_stage!=null?" \u00b7 "+plural(p.days_in_stage,"day"):"")],
  ["interviews","Interviews",p=>{const s=sessions(p);if(!s.done&&!s.left)return none("None yet");
   return s.done+" done"+(s.left?", "+s.left+" to come":"")+(p.open_sessions?", "+p.open_sessions+" with no outcome yet":"")}],
  ["verdicts","Verdicts",p=>p.tally||none("None yet")],
  ["owed","Feedback owed",p=>(p.owed||[]).length?p.owed.join(", "):none()]);
 return rows.filter(r=>!gone.has(r[0]))}
function cmpRemove(d,p,opts,btn){
 const rest=d.people.filter(x=>x.id!==p.id).map(x=>x.id);
 const args={candidate_ids:rest};if(d.highlight&&d.highlight.length)args.highlight=cmpPicks(d).map(x=>x.skill+":"+x.color);if(Number.isInteger(d.job_id))args.job_id=d.job_id;
 btn.disabled=true;announce("Removing "+p.name+".");
 callTool("compare_candidates",args).then(r=>{const nd=r&&r.structuredContent;
  if(r&&r.isError||!nd||!Array.isArray(nd.people)){btn.disabled=false;announce(said(r)||"Couldn't update the comparison.");return}
  ARGS=args;const m=document.getElementById("main");m.replaceChildren(renderCompare(nd,opts));
  const h=m.querySelector("h1");if(h){h.tabIndex=-1;h.focus()}announce(p.name+" removed. Comparing "+nd.people.length+" people.")})}
/* Export \u25be: the file for the hiring manager (no email, phone or notes), and the Share page links */
function exportMenu(d,ps,out){
 const items=[];
 const menu=el("details",{class:"menu-wrap"});
 const close=()=>{menu.open=false};
 const item=(label,fn)=>{const b=el("button",{type:"button"},label);b.addEventListener("click",()=>{close();fn(b)});items.push(el("li",{},b))};
 if(canCall())item("For the hiring manager",()=>exportIds(ps.map(pid),menu.querySelector("summary"),out,0));
 if(d.for_me_url)item("For me",()=>openLink(d.for_me_url,"the Share page"));
 if(d.share_url)item("Share as xlsx",()=>openLink(d.share_url,"the Share page"));
 if(d.hm_url)item("Hiring manager page",()=>openLink(d.hm_url,"the hiring manager view"));
 if(!items.length)return null;
 menu.append(el("summary",{class:"btn small","aria-label":"Export"},"Export \u25be"),el("ul",{class:"menu"},items));
 menu.addEventListener("keydown",e=>{if(e.key==="Escape"&&menu.open){e.stopPropagation();close();menu.querySelector("summary").focus()}});
 return menu}
function decideRow(d,ps){
 const j=d.job||{};const jobName=(j.title||"the job")+(j.company?" ("+j.company+")":"");
 return el("tr",{class:"decide"},el("th",{scope:"row"},"Decide"),ps.map(p=>{
  const status=el("div",{class:"status",role:"status"});const nm=p.name;
  const acts=el("div",{class:"acts",style:"margin:0"});
  const offer=el("button",{class:"btn small",type:"button",needs:"message","aria-label":"Make an offer to "+nm},"Make an offer");
  offer.addEventListener("click",()=>confirmSend(acts,"Make "+firstName(nm)+" an offer?","Make "+nm+" an offer for "+jobName+" (candidate id "+p.candidate_id+", job id "+j.id+"): move them to "+(d.offer_stage||"the offer stage")+", then ask me the terms and use record_offer.",status,p.app_url,nm,()=>offer.focus(),"Yes, send"));
  const pass=el("button",{class:"btn small ghost",type:"button",needs:"message","aria-label":"Pass on "+nm},"Pass");
  pass.addEventListener("click",()=>confirmSend(acts,"Pass on "+firstName(nm)+"?","Pass on "+nm+" for "+jobName+" (candidate id "+p.candidate_id+", job id "+j.id+"): move them to "+(d.out_stage||"the out stage")+".",status,p.app_url,nm,()=>pass.focus(),"Yes, pass"));
  acts.append(offer,pass);return el("td",{},acts,status)}))}
function renderCompare(d,opts){
 if(opts&&opts.onBack)CMP_BACK=opts.onBack;
 const keep=opts||{onBack:CMP_BACK};
 const ps=d.people||[];const wrap=el("div",{});const picks=cmpPicks(d);const fin=isFinal(d);const j=d.job||{};
 const out=el("div",{class:"status",role:"status","aria-live":"polite"});
 const title=fin?"Finalists: "+(j.title||"the job"):"Comparing "+ps.length+" people";
 const count=fin?(ps.length?plural(ps.length,"finalist")+", furthest along first":null):(d.missing&&d.missing.length)?d.missing.length+" chosen "+(d.missing.length===1?"person is":"people are")+" no longer saved":null;
 wrap.append(header({title,count,icons:ps.length?[exportMenu(d,ps,out)]:[],appUrl:fin?d.app_url:null,appLabel:"Open in Talent Search",fullscreen:ps.length>0,refresh:!CMP_BACK}));
 if(CMP_BACK)wrap.append(el("div",{class:"acts",style:"margin:0 0 var(--space-2)"},el("button",{class:"btn small",type:"button",onclick:()=>CMP_BACK()},"\u2190 Back to the list")));
 wrap.append(out);
 if(!ps.length){wrap.append(emptyState(fin?"Nobody has interviewed or reached a late stage yet.":"Nothing to compare."));return wrap}
 if(d.left_out&&d.left_out.length)wrap.append(el("p",{class:"small"},"Showing the first "+ps.length+". Left out: "+d.left_out.map(x=>x.name).join(", ")+"."));
 const canRemove=!fin&&ps.length>2&&canCall();
 const head=el("tr",{},el("th",{scope:"col"},el("span",{class:"sr"},"Row")),
  ps.map((p,i)=>{const rm=canRemove&&p.id?el("button",{class:"btn icon cmp-rm",type:"button","aria-label":"Remove "+p.name+" from the comparison",title:"Remove "+p.name+" from the comparison"},"\u00d7"):null;
   if(rm)rm.addEventListener("click",()=>cmpRemove(d,p,keep,rm));
   const has=picks.length?hlCount({tags:p.tags,current_title:p.title},picks):null;
   return el("th",{scope:"col"},el("span",{class:"cmp-name"},ini(p,i,"sm"),pid(p)?personLink(p.name,p.app_url,pid(p)):p.name,rm),
    has!=null?el("div",{class:"m"},"Has "+has+" of "+picks.length+" highlighted"):null)}));
 const body=cmpRows(d,picks,fin).map(([k,label,cell])=>el("tr",{"data-row":k},el("th",{scope:"row"},label),ps.map(p=>el("td",{},cell(p)))));
 if(fin)body.push(decideRow(d,ps));
 const table=el("table",{class:"ctable",style:"--cols:"+ps.length},el("caption",{class:"sr"},ps.length+" people compared. Each column is a person."),el("thead",{},head),el("tbody",{},body));
 wrap.append(el("div",{class:"cmp-wrap",tabindex:ps.length>3?"0":null,role:"region","aria-label":"Comparison"},table));
 if(fin&&d.more&&d.more.length)wrap.append(el("p",{class:"m"},"Also in late stages: "+d.more.map(m=>m.name+(m.stage?" ("+m.stage+")":"")).join(", ")));
 return wrap}
function render(d){return renderCompare(d)}
