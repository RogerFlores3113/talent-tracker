/* Status view: status_digest and client_report. The update as it will be pasted, on a sheet (.paper), one Copy button
   that copies exactly that text, and what was left out of it, folded away below. Job names link to the app. */
function linkify(line,jobs){
 const list=(jobs||[]).filter(j=>j.title&&j.app_url).sort((a,b)=>b.title.length-a.title.length);
 for(const j of list){let i=line.indexOf(j.title);
  while(i>0&&line[i-1]==="(")i=line.indexOf(j.title,i+1);  // a title inside a person's "(role at company)" is not the job
  if(i>=0)return[line.slice(0,i),jobLink({job:j.title,app_url:j.app_url}),line.slice(i+j.title.length)]}
 return[line]}
function isJobHead(line,jobs){return(jobs||[]).some(j=>j.title&&line.startsWith(j.title)&&/^[,\u00b7]|^ ?\(| \u00b7/.test(line.slice(j.title.length,j.title.length+3)))}
/* the paste text, drawn as headings, short paragraphs and bullets (text only goes in with DOM calls) */
function previewOf(text,jobs){
 const box=el("div",{class:"paper preview",tabindex:"0","aria-label":"The update as it will be pasted"});
 const lines=String(text||"").split("\n");let ul=null,first=true;
 for(const raw of lines){const line=raw.replace(/\s+$/,"");
  if(!line.trim()){ul=null;continue}
  if(/^\s*[-\u2022]\s+/.test(line)){if(!ul){ul=el("ul");box.append(ul)}ul.append(el("li",{},linkify(line.replace(/^\s*[-\u2022]\s+/,""),jobs)));continue}
  ul=null;
  if(first){box.append(el("p",{class:"m"},line));first=false;continue}
  if(isJobHead(line,jobs)){box.append(el("h3",{},linkify(line,jobs)));continue}
  if(/:$/.test(line)&&line.length<60){box.append(el("p",{class:"m"},line));continue}
  box.append(el("p",{},linkify(line,jobs)))}
 return box}
function copyBtn(text,label,aria,primary,near,st){
 const b=el("button",{class:"btn"+(primary?" primary":""),type:"button","aria-label":aria||null},label);
 b.addEventListener("click",()=>copyText(text,near(),st,"Copied. Paste it where you send updates."));return b}
function render(d){
 const wrap=el("div",{});
 const jobs=d.job_links||[];
 const ups=d.update_text?[{for:null,text:d.update_text}]:(d.updates||[]).filter(u=>u&&u.text);
 const isClient=TOOL==="client_report"||(!d.update_text&&d.client);
 const title=isClient?"Client update"+(d.client?": "+d.client:""):"Status update";
 const n=(d.companies||[]).reduce((a,c)=>a+(c.open_jobs||0),0);
 const count=[isClient&&d.since?"Since "+day(d.since):null,!isClient&&n?n+(n===1?" open job":" open jobs"):null].filter(Boolean).join(" \u00b7 ")||null;
 const st=el("div",{class:"status",role:"status"});
 const one=ups.length===1?ups[0]:null;
 const lead=one?[copyBtn(one.text,"Copy update",null,true,()=>wrap.querySelector(".paper"),st)]:[];
 wrap.append(header({title,count,lead,fullscreen:false}),st);
 if(!ups.length){wrap.append(emptyState("There is no update to show right now."));
  if(d.last_sent_copy)wrap.append(previewOf(d.last_sent_copy,jobs));return wrap}
 for(const u of ups){
  if(!one){const s=el("div",{class:"status",role:"status"});
   const row=el("div",{class:"acts",style:"margin:var(--space-3) 0 var(--space-2)"},el("strong",{},"For "+(u.for||"everyone")),
    copyBtn(u.text,"Copy this update","Copy the update for "+(u.for||"everyone"),false,()=>row,s),s);wrap.append(row)}
  wrap.append(previewOf(u.text,jobs))}
 const notes=(d.recruiter_notes||[]).slice();
 for(const o of d.hired_over_openings||[])notes.push(o.title+" has "+o.hired+" hired for "+o.openings+" opening"+(o.openings===1?"":"s")+". Check the number of openings.");
 if(notes.length)wrap.append(el("details",{class:"leftout",style:"margin-top:var(--space-3)"},el("summary",{class:"m"},"Not in the update ("+notes.length+")"),el("ul",{class:"m"},notes.map(x=>el("li",{},x)))));
 return wrap}
