const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const crypto = require("node:crypto");
const vm = require("node:vm");

test("read-only bridge rejects changed account, policy, profile, stale data and untrusted frames",()=>{
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),"desktop-numbering-host-"));
  try{
    const policy=path.join(directory,"policy.json"),indexFile=path.join(directory,"index.json");
    fs.writeFileSync(policy,"policy");
    const claims={"https://api.openai.com/auth":{chatgpt_account_id:"account",chatgpt_user_id:"user"}};
    fs.writeFileSync(path.join(directory,"auth.json"),JSON.stringify({tokens:{account_id:"account",access_token:`fixture.${Buffer.from(JSON.stringify(claims)).toString("base64url")}.fixture`}}));
    const valid={version:1,generatedAt:Date.now(),scope:{codexHome:directory,accountId:"account",userId:"user"},
      policyDigest:crypto.createHash("sha256").update("policy").digest("hex"),entries:[]};
    const handlers=new Map();
    const electron={app:{},ipcMain:{handle:(name,fn)=>handlers.set(name,fn)}};
    const context={module:{exports:{}},URL,Buffer,process:{env:{CODEX_HOME:directory,CODEX_DESKTOP_NUMBERING_INDEX:indexFile,CODEX_DESKTOP_NUMBERING_POLICY:policy},getuid:()=>process.getuid()},
      require:name=>name==="electron"?electron:require(name)};
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../manager/desktop_numbering_host.cjs"),"utf8"),context);
    const handler=handlers.get("cnpb:read-index"),frame={url:"app://-/index.html"},event={senderFrame:frame,sender:{mainFrame:frame}};
    const write=value=>{fs.writeFileSync(indexFile,JSON.stringify(value),{mode:0o600});fs.chmodSync(indexFile,0o600);};
    write(valid);assert.equal(handler(event).scope.accountId,"account");
    for(const value of [{...valid,generatedAt:Date.now()-61000},{...valid,policyDigest:"0".repeat(64)},
      {...valid,scope:{...valid.scope,accountId:"other"}},{...valid,scope:{...valid.scope,codexHome:"/other"}},
      {...valid,scope:{...valid.scope,userId:"other"}}]){
      write(value);assert.equal(handler(event),null);
    }
    write(valid);fs.chmodSync(indexFile,0o644);assert.equal(handler(event),null);
    write(valid);const otherFrame={url:"app://other/index.html"};
    assert.equal(handler({senderFrame:otherFrame,sender:{mainFrame:otherFrame}}),null);
    assert.equal(handler({senderFrame:frame,sender:{mainFrame:{url:frame.url}}}),null);
    fs.renameSync(indexFile,indexFile+".real");fs.symlinkSync(indexFile+".real",indexFile);assert.equal(handler(event),null);
    assert.deepEqual([...handlers.keys()],["cnpb:read-index"]);
  } finally{fs.rmSync(directory,{recursive:true,force:true});}
});
