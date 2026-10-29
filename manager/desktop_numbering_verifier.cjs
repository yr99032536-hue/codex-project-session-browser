const {app} = require("electron");
const fs = require("node:fs");
const path = require("node:path");
let started = false;

exports.run = async (window, directory, readIndex) => {
  if (started) return;
  started = true;
  try {
    for (let attempt = 0; attempt < 45; attempt++) {
      const length = await window.webContents.executeJavaScript("document.body.innerText.trim().length");
      if (length > 30) break;
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
    const index = readIndex();
    const projectIds = [...new Set((index?.entries || []).map(entry => entry.linkedProjectId))];
    for (const project of projectIds) {
      await window.webContents.executeJavaScript(`(() => {
        const id=${JSON.stringify(project)};
        const row=Array.from(document.querySelectorAll('[data-app-action-sidebar-project-id]'))
          .find(element=>element.dataset.appActionSidebarProjectId===id);
        if(row?.getAttribute('aria-expanded')==='false')row.click();
      })()`);
      for (let attempt=0;attempt<20;attempt++) {
        const count=await window.webContents.executeJavaScript(`globalThis.__cnpbNumberingDiagnostics?.[${JSON.stringify(project)}]?.count??0`);
        if(count>=2)break;
        await new Promise(resolve=>setTimeout(resolve,500));
      }
    }
    for(let attempt=0;attempt<5;attempt++){
      const clicked=await window.webContents.executeJavaScript(`(() => {
        const buttons=Array.from(document.querySelectorAll('[role="list"][aria-label^="Chats in "] button'))
          .filter(element=>['Show more','더 보기'].includes(element.innerText.trim()));
        buttons.forEach(element=>element.click());return buttons.length;
      })()`);
      await new Promise(resolve=>setTimeout(resolve,1200));
      if(!clicked)break;
    }
    const inspect = await window.webContents.executeJavaScript(`({
      title:document.title, text:document.body.innerText,
      projects:Array.from(document.querySelectorAll('button,a,[role="button"]')).filter(e=>e.textContent.includes('컴퓨터 관리')).map(e=>({tag:e.tagName,text:e.innerText,aria:e.getAttribute('aria-label'),html:e.outerHTML.slice(0,2200)})),
      rows:Array.from(document.querySelectorAll('[data-app-action-sidebar-project-id]')).map(e=>({id:e.dataset.appActionSidebarProjectId,html:e.parentElement.outerHTML.slice(0,24000)})),
      lists:Array.from(document.querySelectorAll('[aria-label]')).filter(e=>e.getAttribute('aria-label')?.startsWith('Chats in ')).map(e=>({label:e.getAttribute('aria-label'),text:e.innerText,html:e.outerHTML.slice(0,3500)})),
      projectLists:Array.from(document.querySelectorAll('[data-app-action-sidebar-project-id]')).map(project=>{
        const label='Chats in '+project.dataset.appActionSidebarProjectLabel;
        const matches=Array.from(document.querySelectorAll('[role="list"][aria-label]')).filter(list=>list.getAttribute('aria-label')===label);
        return {id:project.dataset.appActionSidebarProjectId,unique:matches.length===1,rows:matches.length===1?
          Array.from(matches[0].querySelectorAll('[data-app-action-sidebar-thread-id]')).map(row=>({id:row.dataset.appActionSidebarThreadId,title:row.dataset.appActionSidebarThreadTitle,text:row.innerText})):[]};
      }),
      diagnostics:globalThis.__cnpbNumberingDiagnostics??null
    })`);
    fs.writeFileSync(path.join(directory,"actual-sidebar.json"),JSON.stringify(inspect,null,2),{mode:0o600});
    fs.writeFileSync(path.join(directory,"actual-sidebar.png"),(await window.webContents.capturePage()).toPNG(),{mode:0o600});
    fs.writeFileSync(path.join(directory,"bridge-status.json"),JSON.stringify({hasIndex:readIndex()!==null}),{mode:0o600});
    const groups=projectIds.map(project=>{
      const expected=index.entries.filter(entry=>entry.linkedProjectId===project).sort((a,b)=>a.number-b.number);
      const actual=inspect.diagnostics?.[project];
      const list=inspect.projectLists.find(list=>list.id===project);
      const entries=new Map(expected.map(entry=>['local:'+entry.threadId,entry]));
      const visible=(list?.rows||[]).filter(row=>entries.has(row.id));
      const domNumbers=visible.map(row=>entries.get(row.id).number);
      return {projectId:project,expected:expected.map(entry=>entry.number),observed:actual?.numbers??[],
        domNumbers,passed:Boolean(list?.unique)&&JSON.stringify(domNumbers)===JSON.stringify(expected.map(entry=>entry.number))&&
          JSON.stringify(actual?.numbers)===JSON.stringify(expected.map(entry=>entry.number))};
    });
    const report={passed:groups.length>0&&groups.every(group=>group.passed)&&Boolean(inspect.text),groups,
      realProjectSidebar:true,syntheticRowsUsed:false,originalProfileWritten:false};
    fs.writeFileSync(path.join(directory,"verification.json"),JSON.stringify(report,null,2),{mode:0o600});
    app.exit(report.passed?0:3);
  } catch(error) {
    fs.writeFileSync(path.join(directory,"actual-error.json"),JSON.stringify({error:String(error),stack:error.stack}),{mode:0o600});
    app.exit(2);
  }
};
