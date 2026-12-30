// Offline smoke test of both dashboard responses, without a browser dependency.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict')
const script=[...fs.readFileSync(__dirname+'/overview.html','utf8').matchAll(/<script>([\s\S]*?)<\/script>/g)].at(-1)[1]
class Element {
  constructor(){this.children=[];this.style={};this.clientWidth=340}
  append(child){this.children.push(child);this.lastChild=child}
  replaceChildren(...children){this.children=children}
  get childElementCount(){return this.children.length}
  getContext(){return new Proxy({},{get:()=>()=>{}})}
}
const elements={},getElementById=id=>elements[id]??=new Element()
getElementById('range').value='1'
getElementById('group').value='water'
const ctx=vm.createContext({document:{getElementById,createElement:()=>new Element(),documentElement:{dataset:{}}},
  location:{search:''},URLSearchParams,localStorage:{},window:{},devicePixelRatio:1,
  getComputedStyle:()=>({getPropertyValue:()=>''})})
vm.runInContext(script.split('window.onresize=draw;load()')[0],ctx)
const t=Math.floor(Date.now()/1000)-10
ctx.fixture={source:'Home',local:true,start:t-3600,end:t,status:'Cloud read OK',active:true,reports:{},
  rows:['Space heating','Hot water','Space heating'].map((mode,i)=>({t:t-120+60*i,mode,tank:42})),
  marks:[t-60],points:[{metric:'xiaomi_placement_verified',t:t-180,value:1},{metric:'xiaomi_ceiling_temperature',t:t-90,value:26},{metric:'xiaomi_floor_temperature',t:t-80,value:22},{metric:'weather_humidity',t:t-120,value:65},{metric:'error_event',t:t-90,value:1},{metric:'error_code_E4',t:t-90,value:1},{metric:'flow_temperature',t,value:37},{metric:'return_temperature',t,value:34}]}
for(const analysis of [undefined,{stats:{dhw_count:1},events:[],incidents:[],daily:[],insights:[]}]){
  ctx.fixture.analysis=analysis
  for(const group of ['water','delta','energy','air','hz','zone','weather','humidity','wind','rain','bedroom','bedroomRH','bedroomDelta']){
    elements.group.value=group
    vm.runInContext('data=latest=fixture;render()',ctx)
    assert.equal(elements.xReadings.lastChild.lastChild.textContent.slice(0,3),'4.0')
    assert.equal(elements.mark.disabled,false)
    assert.match(elements.faults.children[0].textContent,/E4/)
    assert.equal(elements.weather.children[1].lastChild.textContent,'65%')
    if(!analysis)assert.match(elements.events.children[0].lastChild.textContent,/Fault within 10 min/)
    assert.match(elements.status.textContent,/Online/)
    if(group==='delta')assert.match(elements.legend.children[0].lastChild.textContent,/report/)
    if(group==='energy')assert.match(elements.legend.children[0].lastChild.textContent,/missing/)
  }
}
assert.equal(vm.runInContext('JSON.stringify(weatherIntervals([[3600,12],[10800,16]],4500,11200))',ctx),
  '[[4500,7200,12,3600],[10800,11200,16,10800]]')
ctx.historyWindow={...ctx.fixture,start:t-86400,points:[{metric:'weather_temperature',t:t-5400,value:11.2}]}
elements.group.value='weather'
vm.runInContext('latest=historyWindow;data={...fixture,points:[]};render()',ctx)
assert.match(elements.weatherTime.textContent,/update delayed/)
assert.equal(elements.weather.children[0].lastChild.textContent,'11.2°C')
elements.chart.onpointermove({offsetX:60})
assert.match(elements.tip.textContent,/Barcelona 11.2/)
elements.chart.onpointermove({offsetX:300})
assert.doesNotMatch(elements.tip.textContent,/Barcelona/)
assert.match(elements.becaStatus.textContent,/No recent Smart Life reports/)
assert.equal(elements.becaSetup.hidden,false)
assert.equal(elements.becaReadings.childElementCount,0)
const beca=(points,local=true)=>{
  ctx.becaFixture={local,points:points.map(([key,value,time=t])=>({metric:'beca_'+key,value,t:time}))}
  vm.runInContext('latest=data=becaFixture;showBeca()',ctx)
  return elements.becaReadings.children.map(tile=>tile.lastChild.textContent)
}
const sample=[['online',1],['power',0],['room',22.5],['target',23],['mode_heat',1],['fan_low_speed',1]]
assert.deepEqual(beca(sample),['Off','22.5°C','23°C','heat','low speed'])
assert.deepEqual(beca([...sample,['online',0,t+1]]),[])
assert.match(elements.becaStatus.textContent,/offline/)
assert.deepEqual(beca([...sample,['online',1,t+1],['room',21,t+1]],false),['—','21°C','—','—','—'])
assert.equal(elements.becaSetup.hidden,true)
assert.deepEqual(beca([['online',1,t-290],['power',1,t-290]]),[])
assert.match(elements.becaStatus.textContent,/overdue/)
console.log('Dashboard smoke checks passed')
