const {chromium,request}=require(process.env.GST_PLAYWRIGHT_MODULE || 'playwright');
const fs=require('fs'),assert=require('assert'),crypto=require('crypto');
(async()=>{
 const base='http://127.0.0.1:8081',out=require('path').resolve('local-data/mvp-browser');
 const api=await request.newContext({baseURL:base});
 const email=`mvp-${crypto.randomBytes(6).toString('hex')}@example.com`,password=crypto.randomBytes(24).toString('base64url');
 const signup=await api.post('/api/v1/auth/signup',{data:{email,password,workspace_name:'MVP browser verification'}});assert.equal(signup.status(),201);
 const session=await signup.json();const root=`/api/v1/workspaces/${session.workspace_id}`;
 const headers={Authorization:`Bearer ${session.access_token}`};
 fs.writeFileSync(`${out}/session.json`,JSON.stringify({email,password,workspace:session.workspace_id,token:session.access_token}));
 const startWidth=Number(process.env.GST_SMOKE_WIDTH || 1440);
 const browser=await chromium.launch({headless:true});const page=await browser.newPage({viewport:{width:startWidth,height:1000}});
 async function login(){await page.goto(base);await page.getByLabel('Email').fill(email);await page.getByLabel('Password').fill(password);await page.getByRole('button',{name:'Sign in',exact:true}).click();await page.getByLabel('Upload invoices',{exact:true}).first().waitFor();}
 await page.goto(base);await page.keyboard.press('Tab');assert.equal(await page.locator(':focus').getAttribute('id'),'email');assert.equal(await page.locator(':focus').evaluate(e=>getComputedStyle(e).outlineWidth),'2px');
 await login();
 await page.locator('#invoice-upload').setInputFiles(`${out}/invoice.pdf`);await page.getByRole('button',{name:'Upload',exact:true}).click();
 await page.getByRole('img',{name:'Invoice page 1'}).waitFor({timeout:180000});
 await page.getByRole('button',{name:'Zoom in',exact:true}).click();assert.equal(await page.locator('.zoom output').textContent(),'110%');
 await page.getByRole('button',{name:'Findings'}).click();const finding=page.locator('.findings button').first();await finding.click();assert((await page.locator(':focus').getAttribute('id')).startsWith('field-'));
 await page.screenshot({path:`${out}/review-${startWidth}.png`,fullPage:true});
 const expected=JSON.parse(fs.readFileSync(`${out}/expected.json`));
 const values={};function visit(v,path=''){if(v&&typeof v==='object'){if('value'in v){values[path]=v.value??'';return;}Object.entries(v).forEach(([k,c])=>visit(c,`${path}/${k}`));}}visit(expected);
 for(const [section,filter] of [['Details',p=>!p.startsWith('/items/')&&!p.startsWith('/totals/')],['Line items',p=>p.startsWith('/items/')],['Totals',p=>p.startsWith('/totals/')]]){
 await page.getByRole('button',{name:section,exact:true}).click();
 for(const [path,value] of Object.entries(values).filter(([p])=>filter(p))){await page.locator(`[id="field-${path}"]`).fill(value);}
 }
 await page.getByRole('button',{name:'Save corrections',exact:true}).click();await page.getByText('Corrections saved.',{exact:true}).waitFor();
 const list=(await (await api.get(root+'/invoices',{headers})).json()).items;const id=list[0].id;
 const detail=await (await api.get(root+'/invoices/'+id,{headers})).json();assert.equal(detail.base_revision,1);assert.equal(detail.document.seller.gstin.value,expected.seller.gstin.value);
 await login();await page.getByRole('button',{name:'Approve',exact:true}).waitFor();
 page.on('dialog',d=>d.accept());await page.getByRole('button',{name:'Approve',exact:true}).click();await page.getByText('Revision approved.',{exact:true}).waitFor();
 const mapping=await api.put(root+'/export-settings',{headers,data:{company_name:'MVP Disposable Demo',purchase_ledger:'Purchases',cgst_ledger:'Input CGST',sgst_ledger:'Input SGST',supplier_ledgers:{[expected.seller.gstin.value]:'MVP Synthetic Supplier'}}});assert.equal(mapping.status(),200);
 for(const format of ['CSV','Tally XML']){const download=page.waitForEvent('download');await page.getByRole('button',{name:'Download '+format,exact:true}).click();await (await download).saveAs(`${out}/export.${format==='CSV'?'csv':'xml'}`);}
 for(const width of [1280,768,390,320]){await page.setViewportSize({width,height:900});await page.screenshot({path:`${out}/approved-${width}.png`,fullPage:true});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));}
 await page.locator('#invoice-upload').setInputFiles(`${out}/invoice.pdf`);await page.getByRole('button',{name:'Upload',exact:true}).click();await page.getByText(/Already uploaded/).waitFor();
 for(const file of ['mixed.pdf','corrupt.pdf']){await page.locator('#invoice-upload').setInputFiles(`${out}/${file}`);await page.getByRole('button',{name:'Upload',exact:true}).click();await page.locator('.job-progress [role=alert]').filter({hasText:file==='mixed.pdf'?'different invoice numbers':'could not be read'}).waitFor({timeout:180000});await page.screenshot({path:`${out}/${file}-failed.png`,fullPage:true});console.log(file,await page.locator('.job-progress').innerText());}
 await page.route('**/jobs/*', route=>route.fulfill({json:{status:'failed',stage:'awaiting_extraction',extraction_attempts:3,error:{code:'MODEL_TIMEOUT',message:'Extraction timed out. Retry later.'}}}));
 await login();await page.getByText('Extraction timed out. Retry later.',{exact:true}).waitFor();assert(await page.getByRole('button',{name:'Retry extraction',exact:true}).isVisible());
 await page.screenshot({path:`${out}/timeout-fixture-${startWidth}.png`,fullPage:true});
 console.log(JSON.stringify({browserFlow:'passed',startWidth,timeoutDisplay:'browser fixture passed',revision:1,exports:['csv','tally_xml'],widths:[1440,1280,768,390,320],duplicate:'passed'}));
 await browser.close();await api.dispose();
})();

