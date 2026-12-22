const {chromium}=require('playwright-core');
const fs=require('node:fs');
(async()=>{
const browser=await chromium.launch({executablePath:process.env.GRAPH_BROWSER || undefined,headless:true,args:['--no-sandbox','--enable-precise-memory-info']});
let report=[];
for(const size of [50,250,1000,5000]){
 const page=await browser.newPage({viewport:{width:1440,height:900}}); const errors=[];
 await page.route(url=>url.pathname.startsWith('/api/'),r=>r.fulfill({status:200,contentType:'application/json',body:'[]'}));
 await page.route('**/favicon.ico',r=>r.fulfill({status:204}));
 page.on('pageerror',e=>errors.push(e.message)); page.on('console',m=>{if(m.type()==='error')errors.push(m.text())});
 await page.goto((process.env.GRAPH_BENCH_URL || 'http://127.0.0.1:5179/benchmarks/graph.html')+'?size='+size);
 await page.locator('.react-flow__node-evidenceCard').first().waitFor({timeout:60000});
 let initial=await page.evaluate(()=>performance.now()-performance.getEntriesByName('graph-mount')[0].startTime);
 if(size===50){await page.getByRole('button',{name:'All Nodes'}).click(); await page.waitForFunction(()=>document.querySelectorAll('.react-flow__node-evidenceCard').length===50);
 initial=await page.evaluate(()=>performance.now()-performance.getEntriesByName('graph-mount')[0].startTime);}
 await page.locator('.react-flow__node-evidenceCard').first().click();
 const interactive=await page.evaluate(()=>performance.now()-performance.getEntriesByName('graph-mount')[0].startTime);
 if(size===50) await page.getByLabel('Clear selection').click();
 else await page.getByRole('button',{name:'Overview',exact:true}).click();
 await page.waitForTimeout(400);
 const cdp=await page.context().newCDPSession(page); await cdp.send('HeapProfiler.collectGarbage');
 const heap=(await cdp.send('Runtime.getHeapUsage')).usedSize;
 const dom=await page.locator('.react-flow__node').count();
 const canvas=await page.locator('.react-flow').boundingBox();
 await page.evaluate(()=>{window.__frames=[];window.__sampling=true;function frame(t){if(!window.__sampling)return;window.__frames.push(t);requestAnimationFrame(frame)}requestAnimationFrame(frame)});
 await page.mouse.move(canvas.x+canvas.width*.5,canvas.y+canvas.height*.5);
 await page.mouse.down(); await page.mouse.move(canvas.x+canvas.width*.6,canvas.y+canvas.height*.55,{steps:12});await page.mouse.up();
 await page.mouse.wheel(0,-250); await page.waitForTimeout(300);
 const fps=await page.evaluate(()=>{window.__sampling=false;let t=window.__frames;return {frames:t.length,ms:t[t.length-1]-t[0]}});
 let searchMs=null,expandMs=null,filterMs=null;
 if(size>80){
  let t=Date.now();await page.getByLabel('Search all graph records').fill('Person 7');
  await page.getByText(/^[1-9][0-9]* matching records/).waitFor();searchMs=Date.now()-t;
  await page.getByLabel('Search all graph records').fill('');
  t=Date.now();await page.locator('.react-flow__node-evidenceCard').first().click();
  await page.getByRole('button',{name:'Browse relationships'}).waitFor();expandMs=Date.now()-t;
  await page.getByRole('button',{name:'Overview',exact:true}).click();
  t=Date.now();await page.getByText('Filters',{exact:true}).click();
  await page.getByLabel('Person',{exact:true}).uncheck();filterMs=Date.now()-t;
  await page.getByRole('button',{name:'Clear filters'}).click();await page.getByText('Filters',{exact:true}).click();
 }
 await page.waitForTimeout(500);

 report.push({size,initialMountMs:Math.round(initial),interactiveClickMs:Math.round(interactive),domNodes:dom,heapMiB:+(heap/1048576).toFixed(1),animationFps:+(fps.frames*1000/fps.ms).toFixed(1),searchMs,expandMs,filterMs,errors});
 await page.close();
}
console.log(JSON.stringify(report,null,2));
if(process.env.GRAPH_BENCH_REPORT) fs.writeFileSync(process.env.GRAPH_BENCH_REPORT,JSON.stringify(report,null,2));
await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});
