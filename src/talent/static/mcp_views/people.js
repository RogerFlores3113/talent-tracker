/* People view: search results (one card at a time with the initials strip, or a table), one candidate, a save
   (one person or a batch), and saved searches (Run shows the people here). */
const FIELD={current_title:"title",current_company:"company",linkedin_url:"LinkedIn",tags:"skills",work_history:"work history",last_contacted_at:"last contacted"};
function savedText(s){if(s==null||s===false)return null;if(typeof s==="string")return s;
 const changed=s.changed||s.fields||s.updated||[];
 if(s.created||s.status==="saved"||s.status==="created"||s.status==="new")return"Saved";
 if(Array.isArray(changed)&&changed.length)return"Updated: "+changed.map(f=>FIELD[f]||String(f).replace(/_/g," ")).join(", ");
 if(s.status==="unchanged"||s.status==="same")return"Already saved, nothing new";
 return s.label||s.text||(s.status?String(s.status):null)}
const S={people:[],base:[],hl:[],cols:undefined,total:0,idx:0,mode:"card",sel:new Set(),sort:null,dir:"asc",filter:"",hasEmail:false,d:null,origin:"",loading:false,fromTable:false,keyUsed:false,scroll:null};
let HOLD=null,SHOWN=null;

/* a person or a conflict: the one-candidate shapes (get_candidate, save_candidate) */
function personRow(p,extra){return el("li",{},personCard(Object.assign({},p,{app_url:p.app_url}),{headingLevel:3,extra:extra||null}))}
function notSaved(c){
 const wrap=el("div",{});
 wrap.append(el("div",{class:"card"},el("h1",{},c.incoming_name||"Not saved",el("span",{class:"badge"},"Not saved")),
  el("p",{},c.recruiter_note||"Nothing was saved.")));
 if(c.existing)wrap.append(el("h2",{},"Already saved"),el("ul",{class:"plain"},personRow(c.existing)));
 if(c.possible_duplicates&&c.possible_duplicates.length){wrap.append(el("h2",{},"Saved with this name"));
  const ul=el("ul",{class:"plain"});
  for(const d of c.possible_duplicates){const diff=d.differences||[];
   ul.append(personRow(d,diff.length?el("ul",{class:"small"},diff.map(x=>el("li",{},x.field+": saved ",el("b",{},x.saved),", yours ",el("b",{},x.yours)))):el("div",{class:"small muted"},"Nothing you sent differs from what's saved.")))}
  wrap.append(ul)}
 return wrap}
function oneToCard(c){const origin=appOrigin(c.app_url);const out=Object.assign({},c);
 out.jobs=(c.pipelines||[]).map(p=>({job_id:p.job_id,job:p.job_title+(p.job_company?" ("+p.job_company+")":""),job_title:p.job_title,stage:p.stage,since:p.stage_changed_at,
  state:/^(rejected|declined|withdrawn|not a fit|out)/i.test(p.stage)?"lost":/^(hired|placed|started)/i.test(p.stage)?"hired":null,app_url:origin?origin+"/jobs/"+p.job_id:null}));
 out.activity=(c.timeline||[]).filter(t=>t.kind!=="change").slice(0,6).map(t=>({kind:t.kind,at:t.at,body:t.body,job_title:t.job_title,job_company:t.job_company,interviewer:t.interviewer,outcome_note:t.outcome_note,feedback:t.feedback}));
 return out}
function renderOne(c){
 const saved=savedText(c.saved_status);
 const wrap=el("div",{});
 wrap.append(header({title:"Candidate",count:saved||null,appUrl:c.app_url,appLabel:"Open in Talent Search"}));
 wrap.append(personCard(oneToCard(c),{headingLevel:2,color:0}));
 return wrap}

/* lists */
function nextOffset(){return S.base.length}
/* the loaded people in search order (S.base) and in the order shown: most picks first, search order inside each group */
function reorder(){const keep=S.people[S.idx];S.people=hlOrder(S.base,S);const i=keep?S.people.indexOf(keep):-1;S.idx=i<0?Math.min(S.idx,Math.max(0,S.people.length-1)):i}
/* the picks go into the tool's arguments, so Refresh and Back to the list open with them again */
function syncArgs(){if(!ARGS)return;const a=Object.assign({},ARGS);for(const k of["highlight","highlight_skills","highlights","highlighted","hl"])delete a[k];
 const h=hlArgs(S);if(h.length)a.highlight=h;ARGS=a}
function onPicked(){reorder();syncArgs();tellState();reloadForPicks()}
/* The server puts the people with the most picks first across the WHOLE result. When only part of it is loaded and the
   picks change, ask again so the loaded people (and Load next) follow the new order, and the tier counts are the server's. */
let reloadTimer=null,reloadSeq=0;
function keepFocus(fn){const a=document.activeElement;let sel=null;
 if(a&&a.matches&&a.matches(".hlbar button[data-skill]"))sel='.hlbar button[data-skill="'+CSS.escape(a.dataset.skill)+'"]';else if(a&&a.matches&&a.matches("h2.name"))sel="h2.name";
 fn();if(sel){const n=document.querySelector(sel);if(n)n.focus({preventScroll:true})}}
function whichTool(a){return TOOL||(a&&a.name_or_id!=null?"run_saved_search":"search_candidates")}
function reloadForPicks(){clearTimeout(reloadTimer);if(!canCall()||!ARGS||S.total<=S.base.length||!S.d||!Array.isArray(S.d.results))return;
 const seq=++reloadSeq;
 reloadTimer=setTimeout(()=>{const n=Math.min(100,Math.max(50,S.base.length));
  callTool(whichTool(ARGS),Object.assign({},ARGS,{limit:n,offset:0})).then(r=>{const d=r&&r.structuredContent;
   if(seq!==reloadSeq||(r&&r.isError)||!d||!Array.isArray(d.results))return;
   S.base.splice(0,S.base.length,...d.results);S.total=d.total!=null?d.total:S.total;
   S.tiers=Array.isArray(d.pick_tiers)?d.pick_tiers:null;S.tiersFor=S.tiers?hlArgs(S).join("|"):null;
   keepFocus(()=>{reorder();if(S.mode==="table"&&SHOWN)SHOWN.redraw();else draw(false)})})},300)}
/* Refresh asks for as many people as are loaded (up to 100), so ticks on later rows survive it */
window.refreshArgs=a=>{if(!a||a.candidate_ids||!S.d||!Array.isArray(S.d.results)||!/^(search_candidates|run_saved_search)$/.test(whichTool(a)))return a;
 const asked=Number(a.limit)||10,lim=Math.min(100,Math.max(S.base.length,asked));return lim>asked?Object.assign({},a,{limit:lim}):a};
function leadLines(d){
 const out=[];const exact=d.exact_total!=null?d.exact_total:d.total;
 if(d.corrected&&d.suggestion)out.push(el("p",{class:"small"},"Showing results for ",el("b",{},d.suggestion)));
 if(d.no_one_named)out.push(el("div",{class:"card small"},"No one named ",el("b",{},d.no_one_named)," is saved."+(d.results.length?" These people share some of the words, under other names.":"")));
 if(d.closest)out.push(el("p",{class:"m",style:"margin:0 0 var(--space-2)"},"No exact matches. Closest matches:"));
 return out}
function countLine(){const n=S.people.length,t=Math.max(S.total,n);return t>n?n+" of "+t+" people":(t===1?"1 person":t+" people")}
function active(){return S.people[S.idx]}
function mergedCard(p){const full=PCARDS[p.id]||{};const base=leanToCard(p,S.origin);
 return Object.assign({},base,full,{match:p.match,reason:p.reason,closest:p.closest,other_name:p.other_name,app_url:p.app_url||full.app_url,jobs:(full.jobs&&full.jobs.length?full.jobs:base.jobs)})}
function loadMore(btn){if(S.loading)return;S.loading=true;if(btn)btn.disabled=true;announce("Loading more people.");
 const tool=TOOL||(ARGS&&ARGS.name_or_id!=null?"run_saved_search":"search_candidates");
 callTool(tool,Object.assign({},ARGS||{},{limit:50,offset:nextOffset()})).then(r=>{S.loading=false;if(btn)btn.disabled=false;
  const d=r&&r.structuredContent;if(r&&r.isError||!d||!d.results){announce(said(r)||"Couldn't load more.");return}
  const have=new Set(S.base.map(p=>p.id));let add=0;for(const p of d.results)if(!have.has(p.id)){S.base.push(p);add++}
  reorder();S.total=d.total!=null?d.total:S.total;announce("Loaded "+add+" more. "+countLine()+".");draw(false)})}
function moreBtnSpec(){if(S.people.length>=S.total||!canCall())return null;
 const left=S.total-S.people.length;return{label:"Load next "+Math.min(50,left),onClick:loadMore}}

let tellTimer=null;
function tellState(){clearTimeout(tellTimer);tellTimer=setTimeout(()=>{const chosen=S.people.filter(p=>S.sel.has(p.id));
 const p=S.mode==="card"?active():null;
 const bits=[];if(p)bits.push("The recruiter is looking at "+p.name+" (candidate id "+p.id+") in the view.");
 bits.push(chosen.length?"The recruiter selected "+chosen.length+" candidate"+(chosen.length===1?"":"s")+" in the view: "+peopleLabel(chosen)+".":"The recruiter has no candidates selected.");
 tellClaude({shown:p?{id:p.id,name:p.name}:null,selected:chosen.map(x=>({id:x.id,name:x.name}))},bits.join(" "))},250)}
function sendSelection(){refreshXl();tellState()}
/* two people with one name get something to tell them apart: their title, company or email */
function distinct(p){const same=S.people.filter(x=>x.name===p.name).length>1;if(!same)return p.name;
 const extra=role(p.current_title,p.current_company)||p.email||("id "+p.id);return p.name+" ("+extra+")"}

/* card mode: one person at a time; \u2190 and \u2192 (and the arrow keys) flip, the initials strip jumps */
function viewTitle(){const d=S.d||{};return d.saved_search?d.saved_search:d.query?"\u201c"+d.query+"\u201d":"Candidates"}
function tableBtn(on){return el("button",{class:"btn icon",type:"button","aria-label":on?"Show as cards":"Show as table","aria-pressed":on?"true":"false",title:on?"Show as cards":"Show as table",
 onclick:()=>{if(on){S.fromTable=false;setView("card")}else setView("table")}},"\u25a6")}
function cardMode(d){
 const wrap=el("div",{});
 const many=S.people.length>1;
 const prev=el("button",{class:"btn icon",type:"button","aria-label":"Previous person",title:"Previous person"},"\u2190");
 const next=el("button",{class:"btn icon",type:"button","aria-label":"Next person",title:"Next person"},"\u2192");
 const t=Math.max(S.total,S.people.length);
 const head=header({title:viewTitle()+" \u00b7 "+(t===1?"1 person":t+" people"),count:many?(S.idx+1)+" of "+S.people.length:null,icons:many?[prev,next,tableBtn(false)]:[],appUrl:d.app_url,appLabel:"Open in Talent Search",fullscreen:false});
 const counter=head.querySelector(".count");
 wrap.append(head);
 for(const n of leadLines(d))wrap.append(n);
 if(!S.people.length){wrap.append(emptyState("No saved candidates match."));return wrap}
 const pickBar=hlBarNode(S,(n,ti,from)=>cardPick(n,ti,from),()=>{S.hl=[];onPicked();draw(false);announce("Highlights cleared. The usual order is back.");const h2=document.querySelector("h2.name");if(h2)h2.focus({preventScroll:true})},()=>S.base);
 pickBar.draw();wrap.append(pickBar.node);
 const cardPick=(name,isTitle,from)=>{const r=hlApply(S,name,isTitle,S.people);announce(r.text);if(!r.ok)return;onPicked();draw(false);
  const k=hlKey(name,isTitle);const root=document.getElementById("main");
  if(r.added){const b=root.querySelector('.hlbar button[data-skill="'+CSS.escape(k)+'"]');if(b)b.focus({preventScroll:true})}
  else{const nb=root.querySelector(".hlbar button.removable")||root.querySelector("h2.name");if(nb)nb.focus({preventScroll:true})}};
 const region=el("section",{class:"carousel",tabindex:many?"0":null,role:many?"region":null,"aria-roledescription":many?"carousel":null,"aria-label":many?"Candidates":null});
 const slideBox=el("div",{});
 const strip=el("div",{class:"strip",role:"tablist","aria-label":"People"});
 const stripBtns=S.people.map((p,i)=>{const b=el("button",{type:"button",role:"tab","aria-label":distinct(p),title:distinct(p),tabindex:i===S.idx?"0":"-1",onclick:()=>go(i)},ini(p,i));strip.append(b);return b});
 strip.addEventListener("keydown",e=>{const i=stripBtns.indexOf(document.activeElement);if(i<0)return;
  const to=e.key==="ArrowRight"?i+1:e.key==="ArrowLeft"?i-1:e.key==="Home"?0:e.key==="End"?stripBtns.length-1:null;
  if(to==null||to<0||to>=stripBtns.length)return;e.preventDefault();e.stopPropagation();go(to);stripBtns[to].focus()});
 function card(){const p=active();return personCard(mergedCard(p),{headingLevel:2,hl:S,onSkill:cardPick,color:S.idx})}
 function showSlide(){const p=active();
  const c=card();if(!PCARDS[p.id]&&canCall())c.append(el("span",{class:"skel","aria-hidden":"true"}));
  slideBox.replaceChildren(el("div",{role:many?"tabpanel":null,"aria-label":many?(S.idx+1)+" of "+S.people.length+": "+p.name:null},c));
  if(counter)counter.textContent=(S.idx+1)+" of "+S.people.length;
  prev.setAttribute("aria-disabled",S.idx===0?"true":"false");next.setAttribute("aria-disabled",S.idx===S.people.length-1?"true":"false");
  stripBtns.forEach((b,i)=>{b.setAttribute("aria-selected",i===S.idx?"true":"false");b.tabIndex=i===S.idx?0:-1;b.firstChild.classList.toggle("on",i===S.idx)});
  const ids=[];for(let k=S.idx-1;k<=S.idx+2;k++)if(S.people[k])ids.push(S.people[k].id);
  tellState();
  if(ids.some(i=>!PCARDS[i]))fetchCards(ids).then(()=>{if(active()&&active().id===p.id&&PCARDS[p.id]&&!slideBox.contains(document.activeElement)&&S.mode==="card")refill()})}
 function refill(){const g=slideBox.firstChild;if(g)g.replaceChildren(card())}
 function go(i){if(i<0||i>=S.people.length||i===S.idx)return;S.idx=i;showSlide();
  const p=active();announce("Candidate "+(i+1)+" of "+S.people.length+", "+p.name+(roleLine(p)?", "+roleLine(p):""))}
 prev.addEventListener("click",()=>go(S.idx-1));next.addEventListener("click",()=>go(S.idx+1));
 onKeys(region,{ArrowLeft:e=>{e.preventDefault();go(S.idx-1)},ArrowRight:e=>{e.preventDefault();go(S.idx+1)},Home:e=>{e.preventDefault();go(0)},End:e=>{e.preventDefault();go(S.people.length-1)}});
 if(many)region.append(strip);region.append(slideBox);showSlide();wrap.append(region);
 const more=moreBtnSpec();if(more)wrap.append(el("div",{class:"acts"},el("button",{class:"btn small",type:"button",onclick:ev=>more.onClick(ev.currentTarget)},more.label)));
 if(d.suggestion&&!d.corrected)wrap.append(el("p",{class:"small"},"Did you mean ",el("b",{},d.suggestion),"?"));
 return wrap}

/* table mode */
function tableMode(d){
 const wrap=el("div",{});
 const xlOut=el("div",{class:"xlstatus status",role:"status","aria-live":"polite"});
 const xl=el("button",{type:"button",onclick:()=>{menu.open=false;exportXlsx(xl,xlOut)}},"For the hiring manager");XL=xl;XL.dataset.x="1";
 const forMe=el("button",{type:"button",title:"Opens the Share page with email, phone and notes ticked, for your own copy",onclick:()=>{menu.open=false;exportForMe()}},"For me");
 XLWHO=null;
 const allBtn=(canCall()&&!S.sel.size&&S.total>S.people.length)?el("button",{type:"button",onclick:()=>{menu.open=false;loadAllAndExport(allBtn,xlOut)}},"Load all and export"):null;
 const menu=el("details",{class:"menu-wrap"},el("summary",{class:"btn small","aria-label":"Export"},"Export \u25be"),
  el("ul",{class:"menu"},canCall()?el("li",{},xl):null,S.origin?el("li",{},forMe):null,allBtn?el("li",{},allBtn):null));
 wrap.append(header({title:viewTitle()+" \u00b7 "+countLine(),icons:[(canCall()||S.origin)?menu:null,tableBtn(true)],appUrl:d.app_url,appLabel:"Open in Talent Search"}));
 for(const n of leadLines(d))wrap.append(n);
 wrap.append(xlOut);refreshXl();
 const t=peopleTable(S.base,S,{skills:true,origin:S.origin,total:S.total,more:moreBtnSpec(),onSel:sendSelection,bulkExtra:compareBtn,onPick:onPicked,
  onOpen:p=>{S.idx=S.people.indexOf(p);S.fromTable=true;S.scroll={x:t.scroller.scrollLeft,y:(document.scrollingElement||document.documentElement).scrollTop,id:p.id};setView("card")}});
 SHOWN=t;wrap.append(t.node);
 onKeys(wrap,{Escape:e=>{if(e.target&&e.target.tagName==="INPUT"&&e.target.type==="search"&&e.target.value)return;S.fromTable=false;setView("card")}});
 return wrap}

/* The two exports. For the hiring manager: a file with no email, phone or notes (the tool makes it). For me: the Share page,
   with email, phone and notes ticked, where the person picks what goes in. The work is exportIds in kit.js. */
let XL=null,XLWHO=null;
function xlWho(){const ticked=SHOWN&&S.mode==="table"?SHOWN.chosen():S.people.filter(p=>S.sel.has(p.id));
 return ticked.length?{people:ticked,label:ticked.length+" ticked"}:{people:(SHOWN&&S.mode==="table"?SHOWN.shown():S.people).slice(),label:"all "+S.people.length+" shown"}}
function refreshXl(){const w=xlWho();
 if(XL){const part=!S.sel.size&&S.total>S.people.length;  // not everyone is loaded: say what the file will hold
  XL.textContent="For the hiring manager"+(S.sel.size?" ("+S.sel.size+" ticked)":part?" ("+S.people.length+" loaded of "+S.total+")":"");
  XL.setAttribute("aria-label",XL.textContent+". The file has no email, phone or notes.");
  XL.title=part?"Only the "+S.people.length+" people loaded are in the file. Use Load all and export for more, up to 200.":""}
 if(XLWHO&&XLWHO.isConnected)XLWHO.textContent=w.label.charAt(0).toUpperCase()+w.label.slice(1)}
function exportXlsx(btn,out){
 const w=xlWho();const notLoaded=S.sel.size?0:Math.max(0,S.total-S.people.length);
 exportIds(w.people.map(p=>p.id),btn,out,notLoaded,"list")}
function exportForMe(){const w=xlWho();const url=S.origin?S.origin+"/candidates/share?ids="+w.people.slice(0,200).map(p=>p.id).join(",")+"&contact=1&notes=latest"+hlQuery():"";
 if(!url||!w.people.length)return;announce("Opening the Share page for "+w.people.length+(w.people.length===1?" person":" people")+", with email, phone and notes ticked.");openLink(url,"the Share page")}
function hlQuery(){const h=hlList(S).map(x=>x.skill+":"+x.color).join(",");return h?"&hl="+encodeURIComponent(h):""}
/* Load the rest of the found people (up to the 200 a file can hold), then make the same plain list file. */
function loadAllAndExport(btn,out){
 if(S.loading)return;S.loading=true;btn.disabled=true;out.textContent="Loading everyone...";
 const tool=TOOL||(ARGS&&ARGS.name_or_id!=null?"run_saved_search":"search_candidates");
 const step=()=>{if(S.base.length>=S.total||S.base.length>=200){S.loading=false;btn.disabled=false;reorder();
   exportIds(S.base.map(p=>p.id),btn,out,Math.max(0,S.total-S.base.length),"list");return}
  return callTool(tool,Object.assign({},ARGS||{},{limit:50,offset:nextOffset()})).then(r=>{const d=r&&r.structuredContent;
   if(r&&r.isError||!d||!d.results||!d.results.length){S.loading=false;btn.disabled=false;out.textContent=said(r)||"Couldn't load everyone.";return}
   const have=new Set(S.base.map(p=>p.id));for(const p of d.results)if(!have.has(p.id))S.base.push(p);
   S.total=d.total!=null?d.total:S.total;return step()},()=>{S.loading=false;btn.disabled=false;out.textContent="Couldn't load everyone."})};
 step()}
function draw(focus){const m=document.getElementById("main");const d=S.d;
 const n=S.mode==="table"?tableMode(d):cardMode(d);if(SS.name)n.prepend(backBar());m.replaceChildren(n);
 if(focus==="table"&&SHOWN){const sc=S.scroll;S.scroll=null;
  if(sc){SHOWN.scroller.scrollLeft=sc.x;(document.scrollingElement||document.documentElement).scrollTop=sc.y;SHOWN.edges();
   const b=m.querySelector('input.rowpick[data-id="'+sc.id+'"]');const row=b&&b.closest("tr");const nb=row&&row.querySelector("th button.link");if(nb)nb.focus({preventScroll:true});else SHOWN.focusCaption()}
  else SHOWN.focusCaption()}
 else if(focus==="card"){const h=m.querySelector("h2.name");if(h)h.focus()}}
function setView(mode){if(mode===S.mode)return;S.mode=mode;if(mode==="table")S.fromTable=false;
 else reorder();  // cards follow the picks made in the table; the table stays where the person left it (Full screen is its own button)
 draw(mode);announce(mode==="table"?"Showing "+S.people.length+" candidates as a table.":"Showing cards. Candidate "+(S.idx+1)+" of "+S.people.length+".")}
window.onModeChange=()=>{if(S.mode==="table"&&S.d&&!S.cols)draw(false)};  // a wide view shows more columns until the person chooses

function showCompare(ids,btn){
 if(!canCall()){askClaude("Compare these candidates side by side: "+peopleLabel(S.people.filter(p=>ids.includes(p.id))),btn);return}
 btn.disabled=true;announce("Comparing "+ids.length+" people.");
 const cargs={candidate_ids:ids};if(hlList(S).length)cargs.highlight=hlArgs(S);
 if(ARGS&&Number.isInteger(ARGS.job_id))cargs.job_id=ARGS.job_id;  // the hiring manager page is for the job this list is about
 callTool("compare_candidates",cargs).then(r=>{btn.disabled=false;
  const d=r&&r.structuredContent;
  if(r&&r.isError||!d||!Array.isArray(d.people)){announce(said(r)||"Couldn't compare them.");return}
  const was={t:TOOL,a:ARGS};TOOL="compare_candidates";ARGS=cargs;
  const m=document.getElementById("main");
  m.replaceChildren(renderCompare(d,{onBack:()=>{CMP_BACK=null;TOOL=was.t;ARGS=was.a;draw("table")}}));
  const h=m.querySelector("h1");if(h){h.tabIndex=-1;h.focus()}announce("Comparing "+ids.length+" people.")})}
function shareBtn(chosen){const url=S.origin?S.origin+"/candidates/share?ids="+chosen.slice(0,200).map(p=>p.id).join(",")+hlQuery():"";
 if(!url||!chosen.length)return null;
 return el("button",{class:"btn",type:"button",onclick:()=>{announce("Opening the Share page for "+chosen.length+(chosen.length===1?" person":" people")+".");openLink(url,"the Share page")}},"Share as xlsx")}
function compareBtn(chosen){const n=chosen.length;const share=shareBtn(chosen);
 if(n<2||n>6)return[el("button",{class:"btn",type:"button",disabled:"true","aria-disabled":"true",title:"Compare takes 2 to 6"},"Compare "+n),share,el("span",{class:"small muted"},"Compare takes 2 to 6"+(n>6?": select fewer.":": select one more."))].filter(Boolean);
 return[el("button",{class:"btn",type:"button",onclick:ev=>showCompare(chosen.map(p=>p.id),ev.currentTarget)},"Compare "+n),share].filter(Boolean)}

/* ---- saved searches: a row each; Run shows its people here, with Back */
const SS={list:null,name:null};
function ssRow(s){
 const acts=el("div",{class:"acts"});
 const run=el("button",{class:"btn small",type:"button","aria-label":"Run the saved search "+s.name,onclick:()=>runSearch(s,run)},"Run");acts.append(run);
 if(s.app_url)acts.append(el("button",{class:"btn small ghost",type:"button","aria-label":"Open the saved search "+s.name+" in Talent Search",onclick:()=>openLink(s.app_url,"Talent Search")},"Open"));
 const sub=[s.search||"Everyone",s.matches==null?null:(s.matches===1?"1 match":s.matches+" matches"),s.saved_by?"saved by "+s.saved_by:null].filter(Boolean).join(" \u00b7 ");
 return el("div",{class:"vrow"},el("div",{class:"body"},el("span",{class:"k"},s.new_since_opened?s.new_since_opened+" new":"Saved search"),el("strong",{},s.name),el("span",{class:"m"},sub)),acts)}
function backToList(){const m=document.getElementById("main");SS.name=null;TOOL="list_saved_searches";ARGS={};if(SS.list)m.replaceChildren(listView(SS.list));const h=document.getElementById("vtitle");if(h)h.focus()}
function runSearch(s,btn){
 if(!canCall()){askClaude("Run my saved search "+s.name,btn);return}
 btn.disabled=true;announce("Running "+s.name+".");
 callTool("run_saved_search",{name_or_id:s.id,limit:10}).then(r=>{btn.disabled=false;
  const d=r&&r.structuredContent;
  if(r&&r.isError||!d||!Array.isArray(d.results)){announce(said(r)||"Couldn't run that search.");askClaude("Run my saved search "+s.name,btn);return}
  SS.name=s.name;TOOL="run_saved_search";ARGS={name_or_id:s.id};
  const m=document.getElementById("main");const n=renderPeople(d);n.prepend(backBar());m.replaceChildren(n);
  const h=m.querySelector("h1");if(h){h.tabIndex=-1;h.focus()}announce(s.name+": "+d.results.length+" shown.")})}
function backBar(){return el("div",{class:"acts ssback",style:"margin:0 0 var(--space-2)"},el("button",{class:"btn small",type:"button",onclick:backToList},"\u2190 Saved searches"))}
function listView(d){
 const items=d.saved_searches||[];const wrap=el("div",{});
 const news=items.reduce((a,s)=>a+(s.new_since_opened||0),0);
 wrap.append(header({title:"Saved searches",count:items.length?items.length+(items.length===1?" search":" searches")+(news?" \u00b7 "+news+" new people":""):null,appUrl:d.app_url,appLabel:"Open in Talent Search",fullscreen:false}));
 if(!items.length){wrap.append(emptyState("No saved searches yet."));return wrap}
 wrap.append(el("div",{class:"vlist","aria-label":"Saved searches"},items.map(ssRow)));return wrap}

/* ---- a batch save (save_candidates): who was saved, updated, left alone, or needs an answer */
const BFIELD={current_title:"title",current_company:"company",linkedin_url:"LinkedIn",work_history:"work history",email:"email",phone:"phone",location:"location"};
const BGROUPS=[["saved","Saved"],["updated","Updated"],["unchanged","Already saved, nothing new"],["needs_answer","Needs your answer"],["not_saved","Not saved"]];
function bfields(xs){return(xs||[]).map(f=>BFIELD[f]||String(f).replace(/_/g," ")).join(", ")}
function bUrl(id){return S.origin&&id?S.origin+"/candidates/"+id:null}
function bName(c){return c.id?personLink(c.name,c.app_url||bUrl(c.id),c.id):c.name}
function savedRow(r,i){const bits=[];
 if(r.stage)bits.push(r.already_in_job?"already in "+r.stage:"added to "+r.stage);
 if(r.kept&&r.kept.length)bits.push("kept the saved "+bfields(r.kept));
 if(r.held&&r.held.length)bits.push("held for you: "+bfields(r.held));
 if(r.no_contact)bits.push("no email or LinkedIn yet");
 if(r.pipeline_error)bits.push("not added to the job: "+r.pipeline_error);
 const sub=[role(r.current_title,r.current_company),r.location,...bits,...(r.notes||[])].filter(Boolean).join(" \u00b7 ");
 return el("div",{class:"vrow top"},el("div",{style:"display:flex;gap:var(--space-2);min-width:0"},ini(r,i),el("div",{class:"body"},el("strong",{},bName(r)),sub?el("span",{class:"m"},sub):null)))}
function answerRow(r,job){
 const status=el("div",{class:"status",role:"status"});
 const people=(r.possible_duplicates&&r.possible_duplicates.length)?r.possible_duplicates:(r.existing?[r.existing]:[]);
 const acts=el("div",{class:"acts"});
 for(const m of people.slice(0,5)){const b=el("button",{class:"btn small",type:"button","aria-label":"Same person: update "+m.name+" (id "+m.id+") with what you sent for "+r.name},"Same as "+m.name+(m.current_company?", "+m.current_company:""));
  b.addEventListener("click",()=>askOrLink("Update "+m.name+" (candidate id "+m.id+") with what I sent for "+r.name+", they are the same person.",b,status,bUrl(m.id),m.name));acts.append(b)}
 const anyway=el("button",{class:"btn small",type:"button","aria-label":"Save "+r.name+" as someone new"},"Someone new");
 anyway.addEventListener("click",()=>askOrLink("Save "+r.name+" as a new person anyway (create_anyway), they are not any of the saved people with that name"+(job?" and add them to "+job:"")+".",anyway,status,null,null));
 acts.append(anyway);
 return el("div",{class:"vrow top"},el("div",{class:"body"},el("span",{class:"k"},"Nothing saved yet"),el("strong",{},r.name),el("span",{class:"m"},r.recruiter_note||"Is this someone already saved?")),acts,status)}
function batchView(d){
 const wrap=el("div",{});S.origin=appOrigin(d.app_url);const job=d.job?d.job.title+(d.job.company?" ("+d.job.company+")":""):null;
 const got=["saved","updated","unchanged"].reduce((a,k)=>a+(d[k]||[]).length,0);
 const title=got?(d.job?"Saved for "+d.job.title:"Saved people"):((d.needs_answer||[]).length?"Waiting for your answer":"Nobody was saved");
 wrap.append(header({title,count:d.summary||null,appUrl:d.app_url,fullscreen:false,refresh:false}));
 if(d.warning)wrap.append(el("p",{class:"small"},d.warning));
 let n=0;
 for(const[k,label]of BGROUPS){const rs=d[k]||[];if(!rs.length)continue;
  wrap.append(el("div",{class:"label"},label+" ("+rs.length+")"),el("div",{class:"vlist"},rs.map(r=>k==="needs_answer"?answerRow(r,job):k==="not_saved"?el("div",{class:"vrow"},el("div",{class:"body"},el("strong",{},r.name),r.reason?el("span",{class:"m"},r.reason):null)):savedRow(r,n++))))}
 return wrap}
function isBatch(c){return!c.name&&!c.candidate&&BGROUPS.some(([k])=>Array.isArray(c[k]))}

function render(c){
 if(Array.isArray(c.at_a_glance))return renderCompare(c);  // a Refresh of the compare view shown inside this one
 if(Array.isArray(c.saved_searches)){SS.list=c;SS.name=null;return listView(c)}
 if(isBatch(c))return batchView(c);
 if(Array.isArray(c.results)){const n=renderPeople(c);if(SS.name)n.prepend(backBar());return n}
 if(!c.name&&!c.candidate&&(c.conflict||c.needs_confirmation))return notSaved(c);
 if(!c.name&&c.candidate)c=Object.assign({},c.candidate,{saved_status:c.saved_status,app_url:c.app_url||c.candidate.app_url});
 if(!c.name)return emptyState("Nothing to show.");
 return renderOne(c)}
function renderPeople(c){
  const keep=REFRESHING&&S.d&&Array.isArray(S.d.results);  // a Refresh keeps table mode, sort, filter, ticks and picks
  const was={mode:S.mode,sort:S.sort,dir:S.dir,filter:S.filter,hasEmail:S.hasEmail,idx:S.idx,fromTable:S.fromTable};
  S.d=c;S.base=c.results.slice();S.total=c.total!=null?c.total:S.base.length;S.idx=0;S.mode="card";S.sort=null;S.dir="asc";S.filter="";S.hasEmail=false;
  if(keep)Object.assign(S,was);
  hlSeed(S,c);
  S.fromTable=keep?was.fromTable:false;S.origin=appOrigin(c.app_url);
  S.people=hlOrder(S.base,S);S.idx=Math.min(S.idx,Math.max(0,S.people.length-1));syncArgs();
  const ids=new Set(S.people.map(p=>p.id));for(const i of Array.from(S.sel))if(!ids.has(i))S.sel.delete(i);
  fetchCards(S.people.slice(0,3).map(p=>p.id));
  return keep&&S.mode==="table"?tableMode(c):cardMode(c)}
