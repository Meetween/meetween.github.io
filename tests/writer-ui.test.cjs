const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');
const root = path.join(__dirname, '../src/meetween_writer/static');
const tick = () => new Promise(resolve => setImmediate(resolve));
async function settle(){for(let i=0;i<8;i++)await tick();}
async function harness(t,{articles=[],connection=null}={}){
 const dom = new JSDOM(fs.readFileSync(path.join(root,'index.html'),'utf8'),{url:'http://127.0.0.1:8000',runScripts:'outside-only',pretendToBeVisual:true});
 const w=dom.window;
 t.after(()=>w.close());
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
 w.HTMLDialogElement.prototype.close=function(value){this.returnValue=value;this.open=false;this.dispatchEvent(new w.Event('close'));};
 w.URL.createObjectURL=()=> 'blob:test';w.URL.revokeObjectURL=()=>{};
 const drafts=new Map(),calls=[];let delayPut=null,delayImage=null;
 const response=data=>({ok:true,status:200,json:async()=>JSON.parse(JSON.stringify(data))});
 w.fetch=async(url,options={})=>{
  const method=options.method||'GET';calls.push({url,method,body:options.body});
  if(url.endsWith('/connection'))return response(connection||{connected:true,login:'writer',can_publish:true,repository:'test/repo',auth:{running:false}});
  if(url.endsWith('/articles'))return response(articles);
  if(url.endsWith('/jobs'))return response([]);
  if(url.includes('/api/images/'))return {ok:true,status:200,blob:async()=>new w.Blob(['img'])};
  if(url.endsWith('/drafts/new')){
   const id=String(drafts.size+1),value={id,article:{article_id:'',title:'',description:'',image_alt:'',tags:[],date:'2026-12-01T10:00:00+00:00',delta:{ops:[{insert:'\n'}]}},baseline:{},image:'',updated:'2026-12-01T10:00:00+00:00'};
   drafts.set(id,value);return response(value);
  }
  if(url.endsWith('/drafts'))return response([...drafts.values()]);
  const match=url.match(/\/drafts\/(\d+)$/);
  if(match&&method==='PUT'){
   const value=drafts.get(match[1]);value.article={...value.article,...JSON.parse(options.body).article};
   const result=response(value);if(delayPut){const gate=delayPut;delayPut=null;await gate;}
   return result;
  }
  if(/\/drafts\/\d+\/image$/.test(url)&&method==='PUT'){if(delayImage){const gate=delayImage;delayImage=null;await gate;}return response({image:'UklGRg=='});}
  if(match&&method==='DELETE'){drafts.delete(match[1]);return response({ok:true});}
  if(url.includes('/preview'))return response({html:'<p>Preview body</p>'});
  if(url.includes('/publish/'))return response({id:'job',status:'checking'});
  throw new Error('Unexpected request: '+method+' '+url);
 };
 w.eval(fs.readFileSync(path.join(root,'vendor/quill.js'),'utf8'));
 w.eval(fs.readFileSync(path.join(root,'writer.js'),'utf8')+'\nwindow.writerTest={editor,save,openDraft};');
 await settle();
 return {w,drafts,calls,delayNextSave(gate){delayPut=gate;},delayNextImage(gate){delayImage=gate;}};
}
function input(w,id,text){const el=w.document.getElementById(id);el.value=text;el.dispatchEvent(new w.Event('input',{bubbles:true}));}

test('real Quill editor creates and reopens a saved article draft',async t=>{
 const {w,drafts}=await harness(t);const $=id=>w.document.getElementById(id);
 await $('new').onclick();input(w,'title','A new story');input(w,'description','A short preview');input(w,'image-alt','A meeting');
 w.writerTest.editor.setText('Article body\n');await $('save').onclick();
 assert.match($('notice').textContent,/saved on this computer.*not on the website/i);
 assert.equal(drafts.get('1').article.title,'A new story');
 assert.equal(drafts.get('1').article.delta.ops[0].insert,'Article body\n');
 await $('manage').onclick();assert.match($('draft-list').textContent,/A new story/);
 await $('draft-list').querySelector('button').onclick();assert.equal($('title').value,'A new story');
 await $('preview').onclick();assert.equal($('preview-dialog').open,true);assert.match($('page-preview').textContent,/Preview body/);
});

test('a completed old save does not claim that newer typing was saved',async t=>{
 const {w,delayNextSave}=await harness(t);const $=id=>w.document.getElementById(id);
 await $('new').onclick();input(w,'title','First version');
 let release;delayNextSave(new Promise(resolve=>release=resolve));
 const pending=w.writerTest.save();await settle();input(w,'title','Second version');release();await pending;
 assert.equal($('saved').textContent,'Saving…');
 const before=new w.Event('beforeunload',{cancelable:true});w.dispatchEvent(before);assert.equal(before.defaultPrevented,true);
 await w.writerTest.save();assert.match($('saved').textContent,/Saved on this computer/);
});

test('publish confirmation freezes the selected draft and cancellation restores editing',async t=>{
 const {w,calls}=await harness(t);const $=id=>w.document.getElementById(id);
 await $('new').onclick();input(w,'title','Ready story');
 const pending=$('article-form').onsubmit(new w.Event('submit',{cancelable:true}));await settle();
 assert.equal($('confirm-dialog').open,true);assert.equal($('new').disabled,true);assert.equal($('title').disabled,true);
 $('confirm-dialog').close('cancel');await pending;assert.equal($('title').disabled,false);
 assert.equal(calls.filter(c=>c.url.includes('/publish/')).length,0);
 const second=$('article-form').onsubmit(new w.Event('submit',{cancelable:true}));await settle();$('confirm-dialog').close('confirm');await second;
 assert.equal(calls.filter(c=>c.url==='/api/publish/1').length,1);assert.equal($('history-view').hidden,false);
});

test('typing while an image uploads still protects the unsaved text',async t=>{
 const {w,delayNextImage}=await harness(t);const $=id=>w.document.getElementById(id);
 await $('new').onclick();
 Object.defineProperty($('image'),'files',{value:[new w.Blob(['photo'])],configurable:true});
 let release;delayNextImage(new Promise(resolve=>release=resolve));
 const upload=$('image').onchange();await settle();
 input(w,'title','Typed during upload');release();await upload;
 assert.equal($('image-preview').hidden,false);
 const before=new w.Event('beforeunload',{cancelable:true});w.dispatchEvent(before);assert.equal(before.defaultPrevented,true);
});

test('article list shows broken articles and loads thumbnails',async t=>{
 const articles=[
  {article_id:'good-story-1234abcd',title:'Good story',image_alt:'A photo',date:'2026-12-01T10:00:00+00:00',image_sha:'a'.repeat(40)},
  {article_id:'broken-story-1234abcd',broken:true,date:'',message:'This article needs a maintainer to fix its format.'},
 ];
 const {w,calls}=await harness(t,{articles});const $=id=>w.document.getElementById(id);
 await settle();
 const tiles=$('article-list').querySelectorAll('.article-tile');
 assert.equal(tiles.length,2);
 assert.match(tiles[1].textContent,/needs a maintainer/);assert.equal(tiles[1].querySelector('button'),null);
 assert.equal(tiles[0].querySelector('img').src,'blob:test');
 assert.equal(calls.filter(c=>c.url.includes('/api/images/')).length,1);
});

test('sign-in shows the one-time code prominently',async t=>{
 const connection={connected:false,message:'Connect to GitHub to start publishing.',auth:{running:true,message:'Enter the code below.',code:'7405-4800'}};
 const {w}=await harness(t,{connection});const $=id=>w.document.getElementById(id);
 assert.equal($('onboarding').hidden,false);assert.equal($('workspace').hidden,true);
 assert.equal($('auth-code-box').hidden,false);assert.equal($('auth-code').textContent,'7405-4800');
 assert.equal($('connect').disabled,true);
});

test('pasted headings and list styles are mapped to supported formats',async t=>{
 const {w,drafts}=await harness(t);const $=id=>w.document.getElementById(id);
 await $('new').onclick();
 w.writerTest.editor.clipboard.dangerouslyPasteHTML('<h1>Big</h1><h4>Small</h4><p>Body</p>');
 await w.writerTest.save();
 const headers=drafts.get('1').article.delta.ops.filter(op=>op.attributes&&op.attributes.header).map(op=>op.attributes.header);
 assert.deepEqual(headers,[2,3]);
});

test('normal mode has no TEST banner and the usual publish wording',async t=>{
 const {w}=await harness(t);const $=id=>w.document.getElementById(id);
 assert.equal($('test-banner').hidden,true);assert.equal(w.document.title,'MEETWEEN Writer');
});

test('TEST mode shows a banner and names the test site when publishing',async t=>{
 const connection={connected:true,login:'writer',can_publish:true,repository:'Meetween/meetween-staging',auth:{running:false},test:true,site:'https://www.meetween.eu/meetween-staging'};
 const {w}=await harness(t,{connection});const $=id=>w.document.getElementById(id);
 assert.equal($('test-banner').hidden,false);assert.equal(w.document.title,'MEETWEEN Writer (TEST)');
 assert.match($('confirm-note').textContent,/meetween-staging/);
 await $('new').onclick();input(w,'title','Placeholder story');
 const pending=$('article-form').onsubmit(new w.Event('submit',{cancelable:true}));await settle();
 assert.match($('confirm-copy').textContent,/TEST site/);
 $('confirm-dialog').close('cancel');await pending;
});
