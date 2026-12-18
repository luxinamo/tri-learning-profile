'use strict';

// Each figure is a luminous cloud of points on three-dimensional tapered tubes or shells.
// Every archetype owns a distinct four-stop iridescent spectrum with crystalline sparkle
// harmonics and optical four-point star flares in a single GPU draw call.
const ROLE_PALETTES = {
  orbit: [
    [0.16, 0.56, 1.00], // electric cobalt
    [0.04, 0.98, 0.90], // laser aqua
    [0.78, 0.36, 1.00], // orchid violet
    [1.00, 0.86, 0.34], // starlight gold
  ],
  bow: [
    [0.08, 0.62, 1.00], // electric azure
    [0.02, 0.98, 0.86], // neon aqua
    [1.00, 0.68, 0.16], // solar amber
    [1.00, 0.94, 0.56], // champagne spark
  ],
  moon: [
    [0.36, 0.44, 1.00], // starlight indigo
    [0.10, 0.94, 0.98], // ice cyan
    [0.90, 0.28, 0.98], // prism magenta-violet
    [0.98, 0.84, 1.00], // lunar diamond
  ],
  paw: [
    [0.16, 0.50, 1.00], // deep sapphire
    [0.12, 0.96, 0.68], // neon emerald-mint
    [1.00, 0.38, 0.58], // luminous coral-rose
    [1.00, 0.88, 0.66], // warm pearl
  ],
  hammer: [
    [1.00, 0.50, 0.16], // molten copper-amber
    [1.00, 0.86, 0.28], // radiant gold
    [0.08, 0.92, 0.84], // luminous teal
    [1.00, 0.96, 0.78], // forge glint
  ],
  compass: [
    [0.04, 0.86, 0.62], // aurora emerald
    [0.08, 0.95, 1.00], // cyan wave
    [0.68, 0.42, 1.00], // iridescent violet
    [0.82, 1.00, 0.92], // polar star
  ],
  summit: [
    [0.24, 0.66, 1.00], // diamond ice-blue
    [1.00, 0.84, 0.22], // prism gold
    [0.94, 0.40, 0.98], // royal orchid
    [1.00, 0.97, 0.78], // zenith flare
  ],
};

function roleSurface(scene,add){
  const tau=Math.PI*2, sin=Math.sin, cos=Math.cos;
  function tube(n,point,radius,turn=0){
    for(let i=0;i<n;i++){
      const t=i/n,[x,y,z=0]=point(t),[a,b]=point(t+.001);
      const ang=Math.atan2(b-y,a-x),r=typeof radius==='function'?radius(t):radius;
      const count=Math.max(4,Math.round(r*260));
      for(let j=0;j<count;j++){
        const phi=tau*(j+(i%2)*.5)/count, h=cos(phi)*r;
        const u=x-h*sin(ang), v=y+h*cos(ang);
        add(u*cos(turn)-v*sin(turn),u*sin(turn)+v*cos(turn),5+z+r*sin(phi))
      }
    }
  }
  function line(a,b,r=.022,turn=0){
    tube(Math.ceil(Math.hypot(b[0]-a[0],b[1]-a[1])*55),
      t=>a.map((x,i)=>x*(1-t)+b[i]*t),r,turn)
  }
  function ellipse(x,y,rx,ry,angle=0,z=0){
    const n=Math.ceil(ry*106);
    for(let i=0;i<n;i++){
      const b=Math.PI*((i+.5)/n-.5),m=Math.max(3,Math.round(rx*cos(b)*299));
      for(let j=0;j<m;j++){
        const u=rx*cos(b)*cos(tau*j/m),v=ry*sin(b);
        add(x+u*cos(angle)-v*sin(angle),y+v*cos(angle)+u*sin(angle),5+z+.58*rx*cos(b)*sin(tau*j/m))
      }
    }
  }
  const ring=(r,w)=>tube(300,t=>[r*cos(t*tau),r*sin(t*tau)],w);
  switch(scene){
    case 'bow':{
      const turn=.66;
      for(const s of [-1,1]){
        tube(94,t=>[.38-.78*t*t+.04*cos(t*tau),s*t*1.03,.07*sin(Math.PI*t)],t=>.024+.073*(1-t),turn);
        line([-.36,1.03*s],[-.83,0],.013,turn);
        line([.60,.20*s],[1.09,0],t=>.018+.042*sin(t*Math.PI),turn);
        for(let i=0;i<4;i++)line([-.64-i*.085,0],[-.80-i*.085,s*.136],.023,turn);
      }
      line([-.96,0],[1.08,0],.03,turn);break;
    }
    case 'moon':{
      // A thick crescent surrounding a small stellar constellation.
      tube(220,t=>{const a=1.38+4.15*t;return [.05+.77*cos(a),.04+.77*sin(a)]},
        t=>.012+.23*Math.pow(sin(Math.PI*t),1.28));
      const star=(x,y,r)=>tube(92,t=>{const a=tau*t;return [x+r*cos(a)**3,y+1.25*r*sin(a)**3]},.018);
      star(.27,.23,.32);star(.79,.68,.12);star(.82,-.24,.145);
      ellipse(.27,.23,.065,.079);ellipse(-.09,-.36,.046,.046);
      break
    }
    case 'paw':{
      for(const s of [-1,1]){
        ellipse(s*.265,.60,.195,.315,-s*.18);
        ellipse(s*.735,.25,.173,.265,-s*.43,-.05)
      }
      // The palm is a domed, three-lobed cushion.
      for(let i=0;i<35;i++){
        const r=(i+.5)/35,n=Math.round(197*r);
        for(let j=0;j<n;j++){
          const a=tau*j/n,h=1-.19*sin(3*a);
          add(.585*h*r*cos(a),-.395+.49*h*r*sin(a),5+.21*Math.sqrt(1-r*r))
        }
      }
      break
    }
    case 'hammer':{
      const turn=-.54;
      tube(88,t=>[0,-1.09+1.51*t],t=>.094+.024*cos(t*tau),turn);
      tube(87,t=>[-.78+t*1.56,.47],t=>.19+.063*cos(t*tau),turn);
      for(const x of [-.74,-.58,.58,.74])line([x,.21],[x,.73],.028,turn);
      for(let i=0;i<6;i++)line([-.115,-.99+i*.095],[.115,-.93+i*.095],.013,turn);
      break
    }
    case 'compass':{
      ring(.88,.024);ring(.96,.014);
      for(let i=0;i<32;i++){
        const a=i*tau/32;line([.845,0],[i%8?.78:.64,0],i%8?.01:.022,a)
      }
      for(let i=0;i<2;i++){
        const a=1.04+Math.PI*i;
        tube(64,t=>[t*1.08,0,.04],t=>.21*(1-t)+.006,a)
      }
      ellipse(0,0,.122,.122,0,.20);break
    }
    case 'summit':{
      // Three ridges, route and a pennant at the highest point.
      for(const [x,y,r,z] of [[-.62,.06,.53,-.19],[.66,.13,.51,-.2],[0,.54,.89,.15]]){
        for(let j=0;j<13;j++){
          const q=j/13;
          for(const s of [-1,1])line([x,y-q*.70,z+.25*q],[x+s*r*(1-.74*q),-.65,z+.19*q],.011)
        }
      }
      line([0,.54],[0,1.13],.021);
      for(let j=0;j<14;j++)line([0,1.10-j*.019],[.51,.98],.011);
      for(let i=0;i<5;i++)ellipse([-.50,-.13,-.28,.11,0][i],-.65+.28*i,.045,.045,0,.51);
      break
    }
  }
}

// Parametric surfaces, orbit paths and pulse trails share a single GPU draw.
// Guide cards keep their own scene and pointer state. One off-screen renderer
// draws visible cards, and is released when the last guide card is removed.
let guideRenderer=null,guideUsers=0;
function createRenderer(THREE){
  const canvas=document.createElement('canvas');
  const context=canvas.getContext('webgl2',{alpha:true,antialias:false,powerPreference:'low-power'});
  if(!context)throw Error('webgl2');
  return new THREE.WebGLRenderer({canvas,context,alpha:true,antialias:false})
}
window.startProfileMotion = (host, role=null) => {
  const reduce=matchMedia('(prefers-reduced-motion: reduce)');
  const poster=new Image();
  poster.alt='';
  poster.src='assets/'+(role||'orbit')+'.webp';
  host.replaceChildren(poster);
  const shared=!!host.closest('.guide');
  const pal=ROLE_PALETTES[role||'orbit']||ROLE_PALETTES.orbit;
  let surface,output;
  let disposed=false, visible=false, failed=false, loading=false;
  let frame, renderer, geometry, material, scene, camera, width=0, last=0;
  let mx=0,my=0;
  const uniforms={
    clock:{value:0},
    resolution:{value:1},
    colA:{value:new Float32Array(pal[0])},
    colB:{value:new Float32Array(pal[1])},
    colC:{value:new Float32Array(pal[2])},
    colD:{value:new Float32Array(pal[3])},
  };
  const vertexShader=`
    uniform float clock;
    uniform float resolution;
    uniform vec3 colA;
    uniform vec3 colB;
    uniform vec3 colC;
    uniform vec3 colD;
    attribute vec3 seed;
    varying vec3 tint;
    varying float alpha;
    varying float flare;
    varying float glint;
    const float tau=6.283185307;
    mat2 rot(float x){float c=cos(x),s=sin(x);return mat2(c,s,-s,c);}
    void main(){
      float t=clock;
      float u=position.x, v=position.y, layer=position.z;
      float radius=1.0;
      vec3 p;
      flare=0.;
      glint=0.;
      if(layer>4.2){
        p=vec3(u,v,layer-5.);
        float ridge=sin(5.*p.y-3.*p.x+1.45*t);
        p.xz=rot(.32*sin(.73*t)+.15*p.y)*p.xz;
        p.yz=rot(.19*cos(.54*t))*p.yz;
        p.xy=rot(.065*sin(.85*t))*p.xy;
        p+=.009*ridge*(seed-.5);
        float sweep=pow(max(0.,cos(4.*p.y+2.2*p.x-t*2.0)),7.);
        float prism=smoothstep(-.82,.78,p.y-.32*p.x+.18*ridge);
        float edge=smoothstep(.34,1.02,p.x-.46*p.y+.15*sin(t*.7+p.y*2.));
        tint=mix(colA,colB,prism);
        tint=mix(tint,colC,edge);
        float twinkle=step(.82,seed.z)*pow(.5+.5*sin(t*(2.8+3.6*seed.y)+seed.x*43.),5.);
        tint=mix(tint,colD,clamp(sweep*.55+twinkle*.78,0.,1.));
        tint+=vec3(.11,.10,.09)*sweep+vec3(.32,.30,.28)*twinkle;
        glint=twinkle;
        radius=1.45+.88*seed.x+.36*sweep+1.45*twinkle;
        alpha=(.54+.24*sweep+.10*ridge+.26*twinkle)*(.56+.44*smoothstep(-.25,.28,p.z));
      } else if(layer<.5){
        // A rippling chromatic nebula sphere with crystalline sparkle waves.
        float a=tau*u+.19*t;
        float b=(v-.5)*3.14159;
        float ripple=sin(a*3.+4.*b-.67*t);
        float z=cos(b);
        float h=b+z*(.17*ripple+.12*sin(2.*a+2.*b+.36*t));
        float r=1.+z*(.065*ripple+.055*cos(4.*a-3.*b+.8*t))+.03*sin(7.*b-t);
        p=vec3(cos(h)*cos(a),sin(h),cos(h)*sin(a))*r;
        p.xz=rot(p.y*.86+.34*sin(b*3.-.44*t))*p.xz;
        p.yz=rot(.30*sin(.4*t)+.12)*p.yz;
        p.xy=rot(.46+.18*cos(.32*t))*p.xy;
        float wave=cos(b*9.-.64*t+a*2.);
        float streak=pow(max(0.,cos(6.*b+2.*a-.82*t)),5.);
        float twinkle=step(.86,seed.z)*pow(.5+.5*sin(t*(3.1+3.2*seed.y)+seed.x*53.),6.);
        tint=mix(colA,colB,smoothstep(-.82,.82,p.x+p.y+.34*wave));
        tint=mix(tint,colC,smoothstep(.42,1.06,p.x-p.y+.18*sin(t*.6+b*3.)));
        tint=mix(tint,colD,clamp(streak*.52+twinkle*.82,0.,1.));
        tint+=vec3(.24,.22,.16)*streak+vec3(.38,.36,.30)*twinkle;
        glint=twinkle;
        radius=1.18+.82*seed.x+.62*streak+1.45*twinkle;
        alpha=(.42+.48*streak+.14*wave+.24*twinkle)*(.34+.66*smoothstep(-.65,.46,p.z))*smoothstep(.02,.26,z);
      } else if(layer<1.5){
        // Multi-colored drifting starfield dust outside the main sculpture.
        p=vec3(2.*seed-1.)*vec3(1.98,1.50,1.12);
        p.xz=rot(.06*t)*p.xz;
        p.y+=.055*sin(8.*seed.x+t*.55);
        float tw=pow(.5+.5*sin(t*(2.0+2.5*seed.y)+u*47.),3.);
        alpha=(.20+.46*pow(seed.z,3.))*(.62+.38*tw)*smoothstep(.88,1.18,length(p.xy));
        radius=1.12+seed.x*1.45+.9*tw*step(.75,seed.z);
        tint=seed.y<.34?mix(colA,colB,seed.x):seed.y<.68?mix(colB,colC,seed.x):mix(colC,colD,seed.x);
        glint=tw*step(.8,seed.z);
      } else {
        float j=floor(v);
        bool spark=layer>2.5;
        float head=1.65+3.73*j+(.32+.055*j)*t;
        float a=spark?head-u*.92:tau*u;
        float r=1.32+.07*mod(j,3.)+.026*sin(a*3.+t*.3);
        p=vec3(r*cos(a),0.,r*sin(a));
        p.yz=rot(.18+.073*j+.11*sin(.23*t+j))*p.yz;
        p.xy=rot((mod(j,2.)<1.?-.42:.37)+.07*j+.10*cos(.18*t+j))*p.xy;
        vec3 baseOrbit=mod(j,3.)<1.?colB:mod(j,3.)<2.?colC:colD;
        tint=mix(baseOrbit,j<3.?colA:colD,.30+.32*sin(j*3.7+a));
        float occ=mix(.09,1.,max(smoothstep(-.1,.24,p.z),smoothstep(.85,1.1,length(p.xy))));
        alpha=occ*(spark?pow(1.-u,1.85)*.94:.28);
        radius=spark?3.15-1.85*u:1.05;
        if(layer>3.5){
          flare=1.;
          tint=mix(baseOrbit,colD,.48);
          radius=38.+5.*sin(2.1*t+j);
          alpha=occ;
        }
      }
      vec4 eye=modelViewMatrix*vec4(p,1.);
      gl_Position=projectionMatrix*eye;
      gl_PointSize=max(1.,radius*resolution*5./(-eye.z));
    }`;
  const fragmentShader=`
    varying vec3 tint;
    varying float alpha;
    varying float flare;
    varying float glint;
    void main(){
      vec2 d=gl_PointCoord*2.-1.;
      float x=dot(d,d);
      if(x>1.)discard;
      if(flare>.5){
        float halo=.28*exp(-x*4.2)+.82*exp(-x*30.);
        float rayH=exp(-abs(d.y)*13.)*exp(-abs(d.x)*2.4);
        float rayV=exp(-abs(d.x)*13.)*exp(-abs(d.y)*2.4);
        float crossRays=.62*(rayH+rayV);
        vec3 hot=vec3(1.,.99,.95)*(1.-smoothstep(.008,.030,x));
        vec3 col=min(tint*(halo+crossRays)+hot,vec3(1.));
        gl_FragColor=vec4(col,clamp(alpha*(halo+crossRays+.45),0.,1.));
      }else{
        float core=1.-smoothstep(.03,1.,x);
        float star=glint*.45*(exp(-abs(d.x)*9.)*exp(-abs(d.y)*3.5)+exp(-abs(d.y)*9.)*exp(-abs(d.x)*3.5));
        vec3 col=min(tint+vec3(.45,.45,.42)*glint*exp(-x*8.),vec3(1.));
        gl_FragColor=vec4(col,clamp(alpha*(core+star),0.,1.));
      }
    }`;
  function render(){
    const w=host.clientWidth;
    if(!renderer||!w||!visible||document.hidden)return;
    const next=Math.round(w*Math.min(devicePixelRatio,2));
    const height=Math.round(next*.8);
    if(width!==next){
      width=next;
      if(shared){surface.width=width;surface.height=height}
      uniforms.resolution.value=Math.max(.76,width/465);
    }
    if(renderer.domElement.width!==width||renderer.domElement.height!==height){
      renderer.setSize(width,height,false)
    }
    renderer.render(scene,camera);
    if(shared){
      output.clearRect(0,0,width,height);
      output.drawImage(renderer.domElement,0,0)
    }
  }
  function tick(now){
    if(disposed||!visible||document.hidden||failed)return;
    if(reduce.matches){sync();return}
    if(!last||now-last>=30){
      if(last)uniforms.clock.value+=Math.min(now-last,90)/1000;
      last=now;
      scene.rotation.y+=(mx*.25-scene.rotation.y)*.055;
      scene.rotation.x+=(my*.18-scene.rotation.x)*.055;
      render();
    }
    frame=requestAnimationFrame(tick);
  }
  function lost(){failed=true;sync()}
  async function start(){
    loading=true;
    try{
      const THREE=await import('./three.module.js');
      if(disposed||reduce.matches||!visible||document.hidden)return;
      if(shared){
        surface=document.createElement('canvas');
        output=surface.getContext('2d');
        if(!output)throw Error('canvas');
        renderer=guideRenderer??=createRenderer(THREE);
        guideUsers++;
      }else{
        renderer=createRenderer(THREE);
        surface=renderer.domElement
      }
      renderer.domElement.addEventListener('webglcontextlost',lost);
      scene=new THREE.Scene();
      camera=new THREE.PerspectiveCamera(31.5,1.25,.1,20);
      camera.position.z=5.15;
      const positions=[], seeds=[];
      let state=97;
      const rand=()=>((state=Math.imul(1664525,state)+1013904223>>>0)/4294967296);
      function add(x,y,k){positions.push(x,y,k);seeds.push(rand(),rand(),rand())}
      const fine=host.clientWidth>300;
      const rows=fine?124:88, cols=fine?244:168;
      if(role)roleSurface(role,add);
      else for(let i=0;i<rows;i++)for(let j=0;j<cols;j++)add((j+(i%2)*.5)/cols,(i+.5)/rows,0);
      for(let i=0;i<560;i++)add(rand(),0,1);
      for(let k=0;k<6;k++){
        for(let j=0;j<955;j++)add(j/955,k,2);
        for(let j=0;j<136;j++)add(j/136,k,3);
        add(0,k,4);
      }
      geometry=new THREE.BufferGeometry();
      geometry.setAttribute('position',new THREE.Float32BufferAttribute(positions,3));
      geometry.setAttribute('seed',new THREE.Float32BufferAttribute(seeds,3));
      material=new THREE.ShaderMaterial({uniforms,vertexShader,fragmentShader,transparent:true,
        depthTest:false,depthWrite:false,blending:THREE.AdditiveBlending});
      const field=new THREE.Points(geometry,material);
      field.frustumCulled=false;
      scene.add(field);
      render();
    }catch{failed=true}
    finally{loading=false;if(!disposed)sync()}
  }
  function sync(){
    cancelAnimationFrame(frame);last=0;
    const still=failed||reduce.matches||!renderer;
    const content=still?poster:surface;
    if(host.firstChild!==content)host.replaceChildren(content);
    if(failed||reduce.matches||document.hidden||disposed||!visible)return;
    if(!renderer){if(!loading)start();return}
    render();
    frame=requestAnimationFrame(tick);
  }
  const resize=new ResizeObserver(()=>{if(!disposed&&!failed&&!reduce.matches)render()});
  const observer=new IntersectionObserver(([e])=>{visible=e.isIntersecting;if(!disposed)sync()});
  function aim(e){
    if(e.pointerType!=='mouse')return;
    const box=host.getBoundingClientRect();
    mx=2*(e.clientX-box.left)/box.width-1;my=2*(e.clientY-box.top)/box.height-1;
  }
  function reset(){mx=my=0}
  host.addEventListener('pointermove',aim);host.addEventListener('pointerleave',reset);
  resize.observe(host);observer.observe(host);
  document.addEventListener('visibilitychange',sync);
  reduce.addEventListener('change',sync);sync();
  return ()=>{
    disposed=true;cancelAnimationFrame(frame);
    resize.disconnect();observer.disconnect();
    host.removeEventListener('pointermove',aim);host.removeEventListener('pointerleave',reset);
    document.removeEventListener('visibilitychange',sync);reduce.removeEventListener('change',sync);
    renderer?.domElement.removeEventListener('webglcontextlost',lost);
    geometry?.dispose();material?.dispose();
    if(renderer&&(!shared||--guideUsers===0)){
      if(shared)guideRenderer=null;
      renderer.dispose();renderer.forceContextLoss()
    }
  };
};
