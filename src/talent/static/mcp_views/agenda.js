/* Agenda view: list_action_items (Today), list_interviews, list_followups and list_feedback_owed in one card.
   A switch picks the list; each tool opens on its own. The other lists are fetched with their own read tools when the
   chat app lets views call tools (so their counts show), else the switch asks Claude for them. Every change goes
   through Claude (askClaude); Copy only copies. */
const TABS=[["today","Today","list_action_items"],["interviews","Interviews","list_interviews"],["followups","Follow-ups","list_followups"],["owed","Feedback owed","list_feedback_owed"]];
const ASK={today:"Show my Today list.",interviews:"Show my interviews this week.",followups:"Show the follow-ups due.",owed:"Who still owes interview feedback?"};
const AG={tab:"today",data:{},fetched:false};
function tabOf(d){if(Array.isArray(d.items))return"today";if(Array.isArray(d.followups))return"followups";if(Array.isArray(d.people))return"owed";if(Array.isArray(d.loops))return"interviews";return null}
function plural(n,w){return n+" "+w+(n===1?"":"s")}
function lc(s){s=String(s||"");return s.length>1&&s[1]===s[1].toLowerCase()?s.charAt(0).toLowerCase()+s.slice(1):s}
function countOf(tab,d){if(!d)return null;
 if(tab==="today")return(d.items||[]).length;
 if(tab==="interviews")return d.total!=null?d.total:sessionsOf(d).length;
 if(tab==="followups")return(d.followups||[]).length;
 return(d.people||[]).reduce((a,p)=>a+(p.items||[]).length,0)}
function row(cls,kind,title,sub,acts,status){
 return el("div",{class:"vrow"+(cls?" "+cls:"")},el("div",{class:"body"},el("span",{class:"k"},kind),el("strong",{},title),sub?el("span",{class:"m"},sub):null),acts,status)}
function actBox(){return el("div",{class:"acts"})}
function stat(){return el("div",{class:"status",role:"status"})}
function btn(label,cls,aria,on){const b=el("button",{class:"btn"+(cls?" "+cls:""),type:"button",needs:"message","aria-label":aria||null},label);b.addEventListener("click",()=>on(b));return b}

/* ---- Today: the items list_action_items gives, in its order, with its own titles */
const LABEL={interview:"Interview",interview_out:"Interview still on",interview_outcome:"How did it go",interview_result:"Interview result",suggestion:"To-do",stuck:"Stuck",thin:"Needs more candidates",stale:"May be out of date",ai_change:"AI change",shortlist:"Shortlist",followup:"Follow-up due",replied:"Replied",update_due:"Update due",client_chase:"Client feedback",feedback_owed:"Feedback owed",offer:"Offer",openings:"Openings"};
const ROWCLS={interview:"iv",interview_out:"iv",interview_outcome:"iv",interview_result:"iv",offer:"of",openings:"of",stuck:"st",thin:"st",stale:"st",feedback_owed:"st",client_chase:"st",update_due:"st",suggestion:"fu",followup:"fu",replied:"fu"};
const SNOOZE=["suggestion","stuck","thin","stale","followup","client_chase","update_due","feedback_owed","openings"];
function who(i){return i.name||"this person"}
function onJob(i){return i.job?" for "+i.job:""}
function ids(i){return " ("+[i.candidate_id?"candidate id "+i.candidate_id:null,i.job_id?"job id "+i.job_id:null,i.suggestion_id?"to-do id "+i.suggestion_id:null,i.interview_id?"interview id "+i.interview_id:null].filter(Boolean).join(", ")+")"}
/* what each kind offers: [button label, plain request] */
function actionsFor(i){const w=who(i),out=[];
 switch(i.kind){
  case"interview":out.push(["Reschedule","Reschedule "+w+"'s interview"+onJob(i)+". Ask me what new time I want, then use update_interview."+ids(i)]);break;
  case"interview_outcome":out.push(["Record it","Record how "+w+"'s interview"+onJob(i)+" went. Ask me what happened, then save it."+ids(i)]);break;
  case"interview_out":out.push(["Keep it","Keep "+w+"'s interview"+onJob(i)+" on the calendar, they are still in the running."+ids(i)],["Cancel it","Cancel "+w+"'s interview"+onJob(i)+", they are out."+ids(i)]);break;
  case"interview_result":case"replied":if(i.next_stage)out.push(["Move to "+i.next_stage,"Move "+w+" to "+i.next_stage+onJob(i)+ids(i)]);break;
  case"feedback_owed":out.push(["Draft the requests","Draft the feedback requests for "+w+(i.job?" ("+i.job+")":"")+". I will send them."+ids(i)]);break;
  case"followup":out.push(["Show the follow-up","Show me the follow-up to paste to "+w+onJob(i)+ids(i)],["Done","I sent the follow-up to "+w+onJob(i)+". Log it."+ids(i)]);break;
  case"suggestion":out.push(["Done","Mark my to-do as done: "+(i.title||"")+ids(i)]);break;
  case"offer":out.push(["Record offer","Record "+w+"'s offer"+onJob(i)+". Ask me the terms, the start and answer-by dates, then use record_offer."+ids(i)]);break;
  case"stuck":if(i.next_stage)out.push(["Move to "+i.next_stage,"Move "+w+" to "+i.next_stage+onJob(i)+ids(i)]);
   out.push(["What next?","What should I do about "+w+" being stuck"+(i.stage?" in "+i.stage:"")+onJob(i)+"?"+ids(i)]);break}
 if(SNOOZE.includes(i.kind))out.push(["Snooze","Snooze this on my Today list for a week: "+(i.title||LABEL[i.kind])+ids(i)]);
 return out}
function clockText(iso){const d=parseD(iso);if(!d)return"";ABS_USED=true;
 const soon=Math.abs(d-Date.now())<6*864e5;
 try{return d.toLocaleString(undefined,soon?{weekday:"short",hour:"numeric",minute:"2-digit",timeZone:ZONE}:{month:"short",day:"numeric",hour:"numeric",minute:"2-digit",timeZone:ZONE})}catch(e){return when(iso)}}
function kindLine(i){
 if((i.kind==="interview"||i.kind==="interview_out")&&i.when)return LABEL[i.kind]+" \u00b7 "+clockText(i.when);
 if(i.kind==="stuck"){const n=daysSince(i.when);return n!=null?"Stuck "+plural(n,"day"):LABEL.stuck}
 return LABEL[i.kind]||String(i.kind||"")}
function todayRow(i,origin){
 const status=stat(),acts=actBox();
 const url=(i.candidate_id&&origin?origin+"/candidates/"+i.candidate_id:null)||(i.job_id&&origin?origin+"/jobs/"+i.job_id:null)||(origin?origin+"/":null);
 for(const[label,text]of actionsFor(i)){
  const cls="small"+(label==="What next?"?" ai":label==="Snooze"?" ghost":"");
  const b=btn(label,cls,label+": "+(i.name?i.name+", ":"")+(i.title||LABEL[i.kind]),b=>{
   if(/^(Move to |Cancel it)/.test(label))confirmSend(acts,(/^Move/.test(label)?label.replace(/^Move to /,"Move "+(i.name?firstName(i.name):"them")+" to ")+"?":"Cancel "+(i.name?firstName(i.name)+"'s":"this")+" interview?"),text,status,url,i.name||null,()=>b.focus(),null,b);
   else askOrLink(text,b,status,url,i.name||null)});
  acts.append(b)}
 const sub=[i.detail,i.interviewer&&!String(i.detail||"").includes(i.interviewer)?"with "+i.interviewer:null,i.due_text].filter(Boolean).join(" \u00b7 ");
 return row(ROWCLS[i.kind],kindLine(i),i.title,sub,acts.childNodes.length?acts:null,status)}
function todayList(d){const origin=appOrigin(d.app_url);const out=[];const items=d.items||[];
 if(!items.length)out.push(emptyState("Nothing needs you today."));
 out.push(...items.map(i=>todayRow(i,origin)));
 if((d.next_week||[]).length)out.push(el("div",{class:"label"},"Next week"),...d.next_week.map(i=>todayRow(i,origin)));
 if(d.stale_more)out.push(el("p",{class:"m"},d.stale_more+" more stale profiles are not shown."));
 return out}

/* ---- Interviews: this week's sessions, in time order */
function sessionsOf(d){const out=[];for(const lp of d.loops||[])for(const s of lp.sessions||[])out.push(Object.assign({},s,{cand:lp.name,cand_id:lp.candidate_id,cand_url:lp.candidate_url,job:lp.job,job_id:lp.job_id}));
 return out.sort((a,b)=>String(a.at).localeCompare(String(b.at)))}
function goodTz(z){if(!z)return undefined;try{new Intl.DateTimeFormat(undefined,{timeZone:z});return z}catch(e){return undefined}}
function clock(iso,tz){const d=parseD(iso);if(!d)return"";try{return d.toLocaleTimeString(undefined,{hour:"numeric",minute:"2-digit",timeZone:tz})}catch(e){return d.toLocaleTimeString()}}
function dayName(iso,tz){const d=parseD(iso);if(!d)return"";try{return d.toLocaleDateString(undefined,{weekday:"short",month:"short",day:"numeric",timeZone:tz})}catch(e){return day(iso)}}
function sessionName(s){return s.name&&s.name!=="Interview"?s.name:"interview"}
function sessionWords(s,tz){return"interview id "+s.interview_id+" ("+sessionName(s)+") for "+s.cand+(s.job?" ("+s.job+")":"")+(s.all_day?"":" on "+dayName(s.at,tz)+" at "+clock(s.at,tz))}
function interviewRow(s,tz,clashes){
 const status=stat(),acts=actBox();ABS_USED=true;
 const time=s.all_day?"All day":clock(s.at,tz)+(s.end?" to "+clock(s.end,tz):"");
 const kind=dayName(s.at,tz)+" \u00b7 "+time+(s.status==="cancelled"?" \u00b7 Cancelled":"");
 const past=parseD(s.at)&&parseD(s.at)<=new Date();
 const owed=(s.feedback_owed_by&&s.feedback_owed_by.length)||s.needs_outcome;
 if(s.status!=="cancelled"&&past&&owed)acts.append(btn("Record it","small","Record how "+s.cand+"'s "+sessionName(s)+" went",b=>askClaude("Record how "+sessionWords(s,tz)+" went. Ask me what happened and each interviewer's verdict, then save it.",b)));
 if(s.status!=="cancelled"&&!past)acts.append(btn("Reschedule","small","Reschedule "+s.cand+"'s "+sessionName(s),b=>askClaude("Please reschedule "+sessionWords(s,tz)+". Ask me what new time I want, then use update_interview.",b)));
 const sub=[(s.interviewers&&s.interviewers.length)?"With "+s.interviewers.join(", "):"No interviewer named",
  s.feedback_owed_by&&s.feedback_owed_by.length?"feedback owed by "+s.feedback_owed_by.join(", "):null,...clashes].filter(Boolean).join(" \u00b7 ");
 return row("iv"+(clashes.length?" st":""),kind,s.cand+": "+lc(sessionName(s)),sub,acts.childNodes.length?acts:null,status)}
function interviewList(d){const tz=goodTz(d.tz||d.time_zone);const ss=sessionsOf(d);
 if(!ss.length)return[emptyState("No interviews booked this week.")];
 const clashBy={};for(const c of d.clashes||[])for(const id of c.interview_ids||[])(clashBy[id]=clashBy[id]||[]).push("Clash: "+c.text);
 return ss.map(s=>interviewRow(s,tz,clashBy[s.interview_id]||[]))}

/* ---- Follow-ups: who to nudge, with the text to paste */
function followupRow(f){
 const status=stat(),acts=actBox();const nm=f.name||"this person";
 if(f.draft){const c=el("button",{class:"btn small",type:"button","aria-label":"Copy the follow-up text for "+nm},"Copy text");
  c.addEventListener("click",()=>copyText(f.draft,acts,status,"Copied."));acts.append(c)}
 acts.append(btn("Done","small","Ask Claude to mark the follow-up for "+nm+" done",b=>askOrLink("Mark the follow-up \""+(f.label||"Follow-up")+"\" for "+nm+" (candidate id "+f.candidate_id+") on "+(f.job||"the job")+" done. I sent it.",b,status,f.app_url,null)));
 const due=String(f.due||"due");const kind=due.charAt(0).toUpperCase()+due.slice(1)+(f.steps>1?" \u00b7 step "+f.step:"");
 const text=f.draft?"\u201c"+(f.draft.length>110?f.draft.slice(0,110).trimEnd()+"\u2026":f.draft)+"\u201d":(f.job||null);
 return row("fu",kind,nm+": "+lc(f.label||"follow-up"),text,acts,status)}
function followupList(d){
 if(d.has_sequence===false)return[emptyState("This job has no follow-up steps yet.")];
 const fs=d.followups||[];if(!fs.length)return[emptyState("No follow-ups due.")];
 return fs.map(followupRow)}

/* ---- Feedback owed: one row per interview someone still owes feedback on */
function nudgeText(p){const first=firstName(p.name);const items=p.items||[];
 const one=i=>i.candidate+(i.job?" for "+i.job:"")+(i.day?" from "+i.day:"");
 if(items.length===1)return"Hi "+first+", could you add your feedback on "+one(items[0])+"?";
 return"Hi "+first+", could you add your feedback on these interviews?\n"+items.map(i=>"- "+one(i)).join("\n")}
function lateText(i){const n=i.days_overdue||0;return n>0?plural(n,"day")+" overdue":i.chased===false?"not due yet":"due now"}
function owedRow(p,i){
 const status=stat(),acts=actBox();const what=i.session&&i.session!=="Interview"?i.session:"interview";
 const c=el("button",{class:"btn small",type:"button","aria-label":"Copy a reminder to send to "+p.name},"Copy nudge");
 c.addEventListener("click",()=>copyText(nudgeText(p),acts,status,"Copied. Paste it into your message to "+firstName(p.name)+"."));
 acts.append(c,btn("Log feedback","small","Log feedback from "+p.name+" on "+i.candidate,b=>askClaude("Please log feedback from "+p.name+" on "+i.candidate+(i.job?" ("+i.job+")":"")+", interview id "+i.interview_id+" ("+what+", "+i.day+"). Ask me what they said and their verdict, then use add_interview_feedback.",b)));
 return row("st",p.name+" owes "+(p.items||[]).length,i.candidate+": "+lc(what)+(i.day?", "+i.day:""),[i.job,lateText(i)].filter(Boolean).join(" \u00b7 "),acts,status)}
function owedList(d){const ps=(d.people||[]).filter(p=>(p.items||[]).length);
 if(!ps.length)return[emptyState("Nobody owes feedback right now.")];
 return ps.flatMap(p=>p.items.map(i=>owedRow(p,i)))}

/* ---- the switch, and fetching the other lists */
function headCount(tab,d){const n=countOf(tab,d);
 if(tab==="today")return n?plural(n,"thing"):null;
 if(tab==="interviews"){const s=d.start?new Date(d.start+"T12:00:00"):null;return(s?"Week of "+s.toLocaleDateString(undefined,{month:"short",day:"numeric"})+" \u00b7 ":"")+plural(n||0,"session")}
 if(tab==="followups")return n?n+" due":null;
 const ps=(d.people||[]).filter(p=>(p.items||[]).length).length;return ps?plural(ps,"interviewer"):null}
function seg(){const nav=el("nav",{class:"seg","aria-label":"Show"});
 for(const[k,label]of TABS){const n=countOf(k,AG.data[k]);
  const b=el("button",{type:"button","aria-current":k===AG.tab?"true":null,"data-tab":k},label,n!=null?el("span",{class:"n"},String(n)):null);
  b.addEventListener("click",()=>pick(k,b));nav.append(b)}
 return nav}
function pick(k,b){if(k===AG.tab)return;
 if(AG.data[k]){show(k);return}
 if(!canCall()){askClaude(ASK[k],b);return}
 b.disabled=true;loadTab(k).then(ok=>{b.disabled=false;if(ok)show(k);else askClaude(ASK[k],b)})}
function loadTab(k){const t=TABS.find(x=>x[0]===k);return callTool(t[2],{}).then(r=>{const d=r&&r.structuredContent;
 if(r&&r.isError||!d||tabOf(d)!==k)return false;AG.data[k]=d;return true},()=>false)}
function show(k){const t=TABS.find(x=>x[0]===k);TOOL=t[2];ARGS={};showResult(AG.data[k]);
 const f=document.querySelector('.seg button[data-tab="'+k+'"]');if(f)f.focus();announce(t[1]+".")}
/* the other lists' counts: fetched once, quietly, when the chat app lets the view call tools */
function loadOthers(){if(AG.fetched||!canCall())return;AG.fetched=true;
 for(const[k]of TABS)if(!AG.data[k])loadTab(k).then(ok=>{if(!ok)return;const n=document.querySelector('.seg button[data-tab="'+k+'"]');
  if(n&&!n.querySelector(".n"))n.append(el("span",{class:"n"},String(countOf(k,AG.data[k]))))})}
function render(d){const tab=tabOf(d)||"today";AG.tab=tab;AG.data[tab]=d;
 const t=TABS.find(x=>x[0]===tab);
 const wrap=el("div",{});
 wrap.append(header({title:t[1],count:headCount(tab,d),appUrl:d.app_url,fullscreen:false}),seg());
 const list=tab==="today"?todayList(d):tab==="interviews"?interviewList(d):tab==="followups"?followupList(d):owedList(d);
 wrap.append(el("div",{class:"vlist"},...list));
 setTimeout(loadOthers,0);
 return wrap}
