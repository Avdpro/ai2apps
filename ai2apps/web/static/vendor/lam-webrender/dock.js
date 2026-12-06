import {GaussianSplatRenderer} from './renderer.js';
const $ = id => document.getElementById(id);
let state = {}, model;
function expressions() {
    const x=state.x||0, y=state.y||0, strength=Number(state.intensity)||0;
    const blink=state.blink ? Math.max(0, Math.cos(performance.now()/650))**160 : 0;
    const result={eyeBlinkLeft:blink,eyeBlinkRight:blink,eyeLookInLeft:Math.max(0,x),eyeLookOutRight:Math.max(0,x),
        eyeLookOutLeft:Math.max(0,-x),eyeLookInRight:Math.max(0,-x),eyeLookUpLeft:Math.max(0,-y),
        eyeLookUpRight:Math.max(0,-y),eyeLookDownLeft:Math.max(0,y),eyeLookDownRight:Math.max(0,y)};
    const weights={smile:{mouthSmileLeft:1,mouthSmileRight:1},laugh:{mouthSmileLeft:1,mouthSmileRight:1,jawOpen:.5},
        angry:{browDownLeft:1,browDownRight:1},sad:{mouthFrownLeft:1,mouthFrownRight:1,browInnerUp:.6},asking:{browInnerUp:.8,browOuterUpLeft:.6}};
    for(const names of Object.values(weights))for(const name of Object.keys(names))result[name]=0;
    for(const [name,value] of Object.entries(weights[state.expression]||{}))result[name]=strength*value;
    return result;
}
async function open(url,settings) {
    state={...settings};
    // The SDK sizes its drawing buffer from the untransformed stage at construction.
    const head=$('head');head.style.width=head.style.height='512px';
    model=await GaussianSplatRenderer.getInstance(head,url,{alpha:0,getChatState:()=>'Idle',getExpressionData:expressions});
    if(!model)throw Error('LAM renderer initialization failed');
    const zip=model.zipUrls.zip;
    const layout=JSON.parse(await zip.file('avatar/layout.json').async('string'));
    const comp=layout.composition, [w,h]=comp?.size||[512,512], [hw,hh]=comp?.render_size||[512,512];
    const [l,t,r,b]=layout.crop||[0,0,w,h];
    const layers=$('layers');Object.assign(layers.style,{width:w+'px',height:h+'px',left:-l+'px',top:-t+'px'});
    const crop=$('crop');crop.style.width=r-l+'px';crop.style.height=b-t+'px';
    const fit=()=>{const scale=Math.min(innerWidth/(r-l),innerHeight/(b-t));crop.style.transform='scale('+scale+')';crop.style.left=(innerWidth-(r-l)*scale)/2+'px';crop.style.top=(innerHeight-(b-t)*scale)/2+'px';};
    addEventListener('resize',fit);fit();
    if(comp){
        const body=$('body');body.src=await model.unpackFileAsBlob('avatar/body.png');await body.decode();body.hidden=false;
        if(zip.file('avatar/head-mask.png')){
            const maskUrl=await model.unpackFileAsBlob('avatar/head-mask.png');
            const mask=new Image();mask.src=maskUrl;await mask.decode();
            $('mask').style.maskImage='url('+maskUrl+')';$('mask').style.maskSize='100% 100%';
        } else {
            const [start,end]=comp.neck_seam;
            $('mask').style.maskImage='linear-gradient(black '+start+'px, transparent '+end+'px)';
        }
    }
    const m=comp?.head_to_canvas||[[1,0,0],[0,1,0]];
    head.style.transform='matrix('+[m[0][0]*hw/512,m[1][0]*hw/512,m[0][1]*hh/512,m[1][1]*hh/512,m[0][2],m[1][2]].join(',')+')';
    const viewer=model.viewer,cam=viewer.camera;
    // Match the neutral MLX preview camera, in the ARKit rig's translated coordinate system.
    const [ox,oy,oz]=layout.origin;
    cam.position.set(ox-.03667562,oy-.02379893,oz+.74274705);
    cam.quaternion.identity();cam.fov=2*Math.atan(hh/(2*1246.6915))*180/Math.PI;cam.aspect=hw/hh;cam.updateProjectionMatrix();
    if(viewer.controls){viewer.controls.target.set(cam.position.x,cam.position.y,oz);viewer.controls.enabled=false;}
    model.mixer.stopAllAction();model.mixer.timeScale=0;
    const bone=viewer.skinModel.skeleton.getBoneByName('head');
    if(!bone)throw Error('LAM head bone unavailable');
    const neutral=bone.quaternion.clone(),delta=neutral.clone(),euler=bone.rotation.clone();
    const pose=comp?.base_pose,base=(pose?.rotation?.[0]||[0,0,0]).map((v,i)=>v+(pose?.neck?.[0]?.[i]||0));
    const update=viewer.update.bind(viewer);
    viewer.update=(...args)=>{
        const nod=state.nod ? .027*Math.sin(performance.now()/760) : 0;
        delta.setFromEuler(euler.set(base[0]+nod,base[1]+(Number(state.turn)||0)*Math.PI/180,base[2],'YXZ'));
        bone.quaternion.copy(neutral).multiply(delta);bone.updateMatrixWorld(true);
        return update(...args);
    };
    return new Promise((resolve,reject)=>{
        const timer=setTimeout(()=>reject(Error('LAM first frame timed out')),12000);
        const render=viewer.render.bind(viewer);
        viewer.render=(...args)=>{
            const result=render(...args);
            if(viewer.splatRenderReady && viewer.renderer.info.render.calls){
                clearTimeout(timer);viewer.render=render;resolve();
            }
            return result;
        };
    });
}
window.lamDock={open,set(values){
    for(const [key,limit] of [['x',1],['y',1],['turn',25],['intensity',1]]){
        if(Number.isFinite(values?.[key]))state[key]=Math.max(-limit,Math.min(limit,values[key]));
    }
    for(const key of ['blink','nod'])if(typeof values?.[key]==='boolean')state[key]=values[key];
    if(typeof values?.expression==='string')state.expression=values.expression;
},get viewer(){return model?.viewer}};
