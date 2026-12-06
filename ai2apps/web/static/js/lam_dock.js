/* One renderer document per active Gaussian mount. Removing it also releases its worker and GL context. */
window.createLamDock = function(rendererUrl) {
    let frame=null, asset='', ready=null,cancel=null;
    function close(){cancel?.();cancel=null;frame?.remove();frame=null;ready=null;asset='';}
    function preload(){
        if(frame?.isConnected)return;
        const slot=document.querySelector('[data-studio-avatar-preview]');
        if(!slot)return;
        frame=document.createElement('iframe');
        frame.title='LAM';frame.tabIndex=-1;
        Object.assign(frame.style,{position:'absolute',inset:'0',width:'100%',height:'100%',border:'0',opacity:'0',pointerEvents:'none'});
        slot.style.position='relative';
        const current=frame;
        ready=new Promise((resolve,reject)=>{
            const timer=setTimeout(()=>reject(Error('LAM preview load timed out')),12000);
            current.onload=()=>{clearTimeout(timer);const api=current.contentWindow.lamDock;if(api)resolve(api);else reject(Error('LAM WebGL module unavailable'));};
            current.onerror=()=>{clearTimeout(timer);reject(Error('LAM preview unavailable'));};
        });
        ready.catch(()=>{});
        frame.src=rendererUrl;
        slot.append(frame);
    }
    async function open(id,url,settings){
        if(asset)close();
        preload();const current=frame;asset=id;
        if(!current)throw Error('Preview dock unavailable');
        try{
            const api=await ready;
            if(current!==frame)throw Error('Preview closed');
            const cancelled=new Promise((_,reject)=>{cancel=()=>reject(Error('Preview closed'));});
            await Promise.race([api.open(url,settings),cancelled]);
            if(current!==frame)throw Error('Preview closed');
            current.style.opacity='1';
        }catch(e){if(current===frame)close();throw e;}
    }
    return {preload,open,close,set(id,values){if(frame&&id===asset)frame.contentWindow.lamDock?.set(values);}};
};
