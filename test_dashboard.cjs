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
ctx.fixture={portal:true,source:'Home',local:true,start:t-3600,end:t,status:'Cloud read OK',active:true,reports:{},
  rows:['Space heating','Hot water','Space heating'].map((mode,i)=>({t:t-120+60*i,mode,tank:42})),
  marks:[t-60],points:[{metric:'xiaomi_placement_verified',t:t-180,value:1},{metric:'xiaomi_ceiling_temperature',t:t-90,value:26},{metric:'xiaomi_floor_temperature',t:t-80,value:22},{metric:'weather_humidity',t:t-120,value:65},{metric:'error_event',t:t-90,value:1},{metric:'error_code_E4',t:t-90,value:1},{metric:'flow_temperature',t,value:37},{metric:'return_temperature',t,value:34}]}
for(const analysis of [undefined,{stats:{dhw_count:1},events:[],incidents:[],daily:[],insights:[]}]){
  ctx.fixture.analysis=analysis
  for(const group of ['water','delta','energy','air','hz','zone','weather','humidity','wind','rain','bedroom','bedroomRH','bedroomDelta']){
    elements.group.value=group
    vm.runInContext('data=latest=fixture;render()',ctx)
    assert.equal(elements.xReadings.lastChild.lastChild.textContent.slice(0,3),'4.0')
    assert.deepEqual(elements.xReadings.children.map(c=>c.children[0].textContent),['heater','further','sensor bedroom','heater − further'])
    assert.match(elements.xReadings.children[2].lastChild.textContent,/No readings/)
    assert.equal(elements.metrics.children[0].children[1].textContent,'37.0°')
    assert.equal(elements.airSensors.children[1].children[1].textContent,'—')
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
ctx.sensorPoints=[{metric:'beca_online',value:1,t},{metric:'beca_room',value:21.5,t},{metric:'weather_temperature',value:11.2,t:t-3800}]
vm.runInContext('latest={points:sensorPoints};temperatures({t:fixture.end,outdoor:14})',ctx)
assert.equal(elements.airSensors.children[1].children[1].textContent,'21.5°')
assert.equal(elements.airSensors.children[2].children[1].textContent,'14.0°')
assert.match(elements.airSensors.children[3].lastChild.textContent,/Estimate.*stale/)
ctx.sensorPoints[0].value=0
vm.runInContext('temperatures({})',ctx)
assert.equal(elements.airSensors.children[1].lastChild.textContent,'Thermostat offline')
assert.match(vm.runInContext("evidenceText(['Outlet 31 C, floor 23 C'])",ctx),/^heater 31 C, further 23 C/)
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
const bedroom=(points)=>{
  ctx.thermometers={local:true,placement:true,points:points.map(([key,age,value])=>({metric:'xiaomi_'+key,t:t-age,value}))}
  return vm.runInContext('latest=data=thermometers;showBedroom();bedroomPairs(data.points,true)',ctx)
}
const high='ceiling_temperature',low='floor_temperature'
const loose=bedroom([[high,700,25],[low,200,23]])
assert.equal(loose.length,1)
assert.equal(loose[0].approximate,true)
assert.match(elements.xStatus.textContent,/Approximate.*stale.*500 s apart/)
assert.equal(bedroom([[high,700,25],['placement_verified',300,1],[low,200,23]]).length,0)
assert.equal(bedroom([[high,700,25],[low,99,23]]).length,0)
assert.equal(bedroom([[high,1300,25],[low,900,23]]).length,1)
assert.match(elements.xStatus.textContent,/over 20 minutes/)
const preferred=bedroom([[high,350,25],[low,330,23],[high,20,24]])
assert.equal(preferred.length,1)
assert.equal(preferred[0].approximate,false)
ctx.health={checked:t,storage:'ok',backup:'2026-12-30'}
vm.runInContext('data={local:true,monitor:health};showMonitor()',ctx)
assert.match(elements.monitorSummary.textContent,/Database verified/)
ctx.health.checked=t-2200
vm.runInContext('showMonitor()',ctx)
assert.match(elements.monitorSummary.textContent,/overdue/)
vm.runInContext('data.local=false;showMonitor()',ctx)
assert.equal(elements.monitorPanel.hidden,true)
console.log('Dashboard smoke checks passed')
async function checkPortal(){
  const calls=[]
  ctx.AbortSignal=AbortSignal
  ctx.fetch=async path=>{
    calls.push(path)
    return {ok:true,json:async()=>path==='/xiaomi/status'?{signed_in:true,paired:true}:{linked:true,selected:0}}
  }
  ctx.location.hash='#health'
  await vm.runInContext('showPortal()',ctx)
  assert.equal(elements.healthView.hidden,true)
  assert.equal(elements.navHealth.hidden,true)
  assert.equal(elements.navXiaomi.href,'#bedroom')
  assert.equal(elements.navSmart.href,'#fan-coil')
  assert.deepEqual(calls,[])
  await vm.runInContext('data={local:true};showPortal()',ctx)
  assert.equal(elements.upgradeNotice.hidden,false)
  assert.equal(elements.navHealth.hidden,true)
  ctx.location.hash=''
  await vm.runInContext('data=latest=fixture;showPortal()',ctx)
  assert.equal(elements.upgradeNotice.hidden,true)
  assert.equal(elements.navXiaomi.href,'/xiaomi/')
  assert.equal(elements.navSmart.href,'/smartlife/')
  assert.deepEqual(calls,[])
  ctx.location.hash='#health'
  await vm.runInContext('showPortal()',ctx)
  assert.deepEqual(calls,['/xiaomi/status','/smartlife/status'])
  assert.equal(elements.healthView.hidden,false)
  assert.equal(elements.overview.hidden,true)
  assert.equal(elements.xHealth.textContent,'Sensors paired')
  assert.equal(elements.slHealth.textContent,'Thermostat selected')
  ctx.fetch=async()=>({ok:false})
  await vm.runInContext('showPortal()',ctx)
  assert.equal(elements.xHealth.textContent,'Status unavailable')
  ctx.location.hash='#overview'
  await vm.runInContext('showPortal()',ctx)
  assert.equal(elements.healthView.hidden,true)
  assert.equal(elements.overview.hidden,false)
  assert.doesNotMatch(fs.readFileSync(__dirname+'/overview.html','utf8'),/127\.0\.0\.1:\d+/)
}
checkPortal().then(()=>console.log('Portal checks passed')).catch(error=>{console.error(error);process.exitCode=1})

ctx.reversedSample={points:[{metric:'xiaomi_ceiling_temperature',value:23},{metric:'xiaomi_floor_humidity',value:35}],analysis:{candidates:[{bedroom:{ceiling:23,floor:31,ceiling_t:1,floor_t:2,delta:-8},evidence:['Outlet 23 C']}]}}
vm.runInContext('correctRoles(reversedSample);correctRoles(reversedSample)',ctx)
assert.equal(ctx.reversedSample.points[0].metric,'xiaomi_floor_temperature')
assert.equal(ctx.reversedSample.points[1].metric,'xiaomi_ceiling_humidity')
assert.equal(ctx.reversedSample.analysis.candidates[0].bedroom.delta,8)
assert.equal(ctx.reversedSample.analysis.candidates[0].bedroom.ceiling_t,2)
