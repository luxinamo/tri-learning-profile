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
  pulse: [
    [0.08, 0.62, 1.00], // electric azure
    [0.02, 0.98, 0.86], // neon aqua
    [1.00, 0.68, 0.16], // solar amber
    [1.00, 0.94, 0.56], // champagne spark
  ],
  lattice: [
    [0.36, 0.44, 1.00], // starlight indigo
    [0.10, 0.94, 0.98], // ice cyan
    [0.90, 0.28, 0.98], // prism magenta-violet
    [0.98, 0.84, 1.00], // lunar diamond
  ],
  prism: [
    [0.16, 0.50, 1.00], // deep sapphire
    [0.12, 0.96, 0.68], // neon emerald-mint
    [1.00, 0.38, 0.58], // luminous coral-rose
    [1.00, 0.88, 0.66], // warm pearl
  ],
  bridge: [
    [1.00, 0.50, 0.16], // molten copper-amber
    [1.00, 0.86, 0.28], // radiant gold
    [0.08, 0.92, 0.84], // luminous teal
    [1.00, 0.96, 0.78], // forge glint
  ],
  glyph: [
    [0.04, 0.86, 0.62], // aurora emerald
    [0.08, 0.95, 1.00], // cyan wave
    [0.68, 0.42, 1.00], // iridescent violet
    [0.82, 1.00, 0.92], // polar star
  ],
  horizon: [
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
        const cz=Math.max(-.55,Math.min(.55,z+r*sin(phi)));
        add(u*cos(turn)-v*sin(turn),u*sin(turn)+v*cos(turn),5+cz)
      }
    }
  }
  function line(a,b,r=.022,turn=0){
    const az=a[2]||0, bz=b[2]||0;
    const dist=Math.hypot(b[0]-a[0],b[1]-a[1],bz-az);
    tube(Math.max(8,Math.ceil(dist*55)),
      t=>[a[0]*(1-t)+b[0]*t,a[1]*(1-t)+b[1]*t,az*(1-t)+bz*t],r,turn)
  }
  function ellipse(x,y,rx,ry,angle=0,z=0){
    const n=Math.max(6,Math.ceil(ry*106));
    for(let i=0;i<n;i++){
      const b=Math.PI*((i+.5)/n-.5),m=Math.max(3,Math.round(rx*cos(b)*299));
      for(let j=0;j<m;j++){
        const u=rx*cos(b)*cos(tau*j/m),v=ry*sin(b);
        const cz=Math.max(-.55,Math.min(.55,z+.58*rx*cos(b)*sin(tau*j/m)));
        add(x+u*cos(angle)-v*sin(angle),y+v*cos(angle)+u*sin(angle),5+cz)
      }
    }
  }
  function arc(r,a0,a1,w=.024,z=0){
    const n=Math.max(16,Math.ceil(Math.abs(a1-a0)*r*64));
    tube(n,t=>{const a=a0+(a1-a0)*t;return [r*cos(a),r*sin(a),z]},w);
  }
  function star(x,y,r,z=0,w=.018){
    tube(84,t=>{const a=tau*t;return [x+r*cos(a)**3,y+r*sin(a)**3,z]},w);
  }
  switch(scene){
    case 'pulse':{
      // 注意力障碍: Short high-energy attention pulse + broken radar arcs & stimulus sparks in open gaps.
      const wave=[
        [-1.08,0,.04],[-.66,0,.04],[-.48,.22,.10],[-.32,-.28,.08],
        [-.12,.76,.16],[.10,-.64,.14],[.30,.46,.10],[.48,-.16,.06],
        [.66,.14,.04],[.80,0,.04],[1.08,0,.04],
      ];
      for(let i=0;i<wave.length-1;i++){
        const p=wave[i], q=wave[i+1];
        const peak=(i>=3&&i<=6);
        line(p,q,peak?.044:.025);
        line([p[0],p[1]*.72,(p[2]||0)-.20],[q[0],q[1]*.72,(q[2]||0)-.20],.012);
      }
      // Segmented short-window radar arcs with clean open gaps for popping stimulus sparks
      const segs=[[.24,1.12],[1.78,2.66],[3.38,4.26],[4.92,5.80]];
      for(const [a0,a1] of segs){
        arc(.90,a0,a1,.025,-.06);
        arc(1.06,a0+.14,a1-.14,.013,.08);
      }
      for(let i=0;i<16;i++){
        const a=i*tau/16;
        line([.80*cos(a),.80*sin(a),-.04],[.93*cos(a),.93*sin(a),-.04],i%4===0?.016:.009);
      }
      // Popping attention-distraction sparks cleanly positioned inside the open radar gaps
      for(const [ang,r,sr] of [[1.45,.96,.15],[4.58,.96,.14],[.02,.96,.13]]){
        const sx=r*cos(ang), sy=r*sin(ang);
        star(sx,sy,sr,.16,.016);
        ellipse(sx,sy,.038,.038,0,.18);
      }
      ellipse(-.12,.76,.056,.056,0,.18);
      ellipse(.10,-.64,.048,.048,0,.16);
      break;
    }
    case 'lattice':{
      // 规则依赖: Nested isometric precision cube lattice with deterministic sequential step ring.
      const rot3=([x,y,z])=>{
        const ya=.64, xa=.46;
        const x1=x*cos(ya)+z*sin(ya), z1=-x*sin(ya)+z*cos(ya);
        const y2=y*cos(xa)-z1*sin(xa), z2=y*sin(xa)+z1*cos(xa);
        return [x1,y2,z2*.42];
      };
      const cube=(s,r,nodes=false)=>{
        const v=[];
        for(const x of [-s,s])for(const y of [-s,s])for(const z of [-s,s])v.push(rot3([x,y,z]));
        const edges=[[0,1],[0,2],[0,4],[1,3],[1,5],[2,3],[2,6],[3,7],[4,5],[4,6],[5,7],[6,7]];
        for(const [i,j] of edges)line(v[i],v[j],r);
        if(nodes)for(const p of v)ellipse(p[0],p[1],.046,.046,0,p[2]);
        return v;
      };
      const outer=cube(.66,.028,true);
      const inner=cube(.33,.023,true);
      for(let i=0;i<8;i++)line(outer[i],inner[i],.014);
      // Crisp ordered grid divisions on the visible crystal faces
      for(const u of [-.22,.22]){
        line(rot3([u,-.66,.66]),rot3([u,.66,.66]),.012);
        line(rot3([-.66,u,.66]),rot3([.66,u,.66]),.012);
        line(rot3([.66,-.66,u]),rot3([.66,.66,u]),.012);
        line(rot3([.66,u,-.66]),rot3([.66,u,.66]),.012);
      }
      // Deterministic sequential step nodes encircling the cube (no skipped steps)
      const steps=8;
      for(let i=0;i<steps;i++){
        const a=i*tau/steps+.22, b=(i+1)*tau/steps+.22;
        const p=rot3([1.02*cos(a),0,1.02*sin(a)]);
        const q=rot3([1.02*cos(b),0,1.02*sin(b)]);
        line(p,q,.014);
        ellipse(p[0],p[1],.042,.042,0,p[2]);
      }
      ellipse(0,0,.088,.088,0,.08);
      break;
    }
    case 'prism':{
      // 2E: High-contrast twin crystal prisms (soaring cognitive peak + compact lower prism) with spectral bridge.
      const apex=[-.36,1.00,.08];
      const base=[[-.78,-.56,.16],[-.26,-.68,.30],[.06,-.52,-.08],[-.46,-.42,-.24]];
      const mid=base.map(p=>[p[0]*.52+apex[0]*.48,p[1]*.52+apex[1]*.48,p[2]*.52+apex[2]*.48]);
      for(let i=0;i<4;i++){
        const j=(i+1)%4;
        line(apex,base[i],.034);
        line(base[i],base[j],.025);
        line(mid[i],mid[j],.016);
      }
      for(let k=1;k<6;k++){
        const f=k/6;
        const p=[base[0][0]*(1-f)+base[1][0]*f,base[0][1]*(1-f)+base[1][1]*f,base[0][2]*(1-f)+base[1][2]*f];
        line(apex,p,.011);
      }
      ellipse(apex[0],apex[1],.068,.068,0,.14);
      // Halo ring orbiting just below the high cognitive peak
      tube(96,t=>{const a=t*tau;return [apex[0]+.28*cos(a),apex[1]-.24+.08*sin(a),.18*sin(a)]},.014);

      // Compact contrasting lower crystal prism on the right
      const loTop=[.62,-.02,.06];
      const loBase=[[.34,-.58,.14],[.68,-.66,.22],[.92,-.54,-.06],[.58,-.46,-.18]];
      for(let i=0;i<4;i++){
        const j=(i+1)%4;
        line(loTop,loBase[i],.028);
        line(loBase[i],loBase[j],.022);
      }
      ellipse(loTop[0],loTop[1],.058,.058,0,.12);

      // Graceful luminous contrast arc bridging the tall peak to the lower peak
      tube(84,t=>{
        const x=apex[0]*(1-t)+loTop[0]*t;
        const y=apex[1]*(1-t)+loTop[1]*t+.14*sin(Math.PI*t);
        return [x,y,.14*sin(Math.PI*t)];
      },t=>.016+.012*sin(Math.PI*t));
      // Minimalist elevation comparison dashes in the open space between the two peaks
      for(const y of [.96,.48,-.02]){
        line([.14,y,.02],[.30,y,.02],.013);
      }
      line([-.88,-.74,0],[.98,-.74,0],.016);
      break;
    }
    case 'bridge':{
      // 迁移性障碍: Grounded familiar platform + stepped arch bridge crossing to an abstract target platform.
      const disc=(cx,cy,rx,ry,z,w)=>{
        tube(120,t=>{const a=t*tau;return [cx+rx*cos(a),cy+ry*sin(a),z+.08*sin(a)]},w);
      };
      // Left grounded familiar platform (dense concentric foundation)
      disc(-.70,-.36,.36,.15,.08,.034);
      disc(-.70,-.48,.34,.14,.06,.022);
      disc(-.70,-.36,.20,.08,.09,.020);
      for(let i=0;i<6;i++){
        const a=i*tau/6;
        line([-.70+.34*cos(a),-.36+.14*sin(a),.08],[-.70+.34*cos(a),-.48+.14*sin(a),.06],.015);
      }
      ellipse(-.70,-.24,.068,.068,0,.14);

      // Right elevated abstract target platform (crystalline octahedron + concentric ring)
      disc(.72,.14,.32,.13,-.04,.028);
      disc(.72,.14,.17,.07,-.03,.016);
      const tx=.72, ty=.56;
      const dPts=[[tx,ty+.30,0],[tx+.23,ty,.10],[tx,ty-.25,0],[tx-.23,ty,-.10]];
      for(let i=0;i<4;i++)line(dPts[i],dPts[(i+1)%4],.025);
      line(dPts[0],dPts[2],.013);line(dPts[1],dPts[3],.013);
      ellipse(tx,ty,.054,.054,0,.06);

      // Clean double-ribbed luminous arch + crisp floating stepping slabs across the transfer gap
      tube(110,t=>{
        const x=-.66+1.34*t;
        const y=-.32+.46*t+.44*sin(Math.PI*t);
        return [x,y,.10*sin(Math.PI*t)];
      },t=>.022+.018*sin(Math.PI*t));
      tube(96,t=>{
        const x=-.64+1.30*t;
        const y=-.42+.46*t+.24*sin(Math.PI*t);
        return [x,y,-.08*sin(Math.PI*t)];
      },.014);
      for(let i=1;i<=5;i++){
        const t=i/6;
        const sx=-.66+1.34*t;
        const sy=-.34+.46*t+.24*sin(Math.PI*t);
        line([sx-.095,sy,.06],[sx+.095,sy,.06],.026);
        line([sx-.06,sy-.05,.04],[sx+.06,sy-.05,.04],.012);
      }
      break;
    }
    case 'glyph':{
      // 语言性学习障碍: Open 3D luminous book pages with floating decoded glyph cards & ordered sequence beads.
      for(const s of [-1,1]){
        for(let k=0;k<7;k++){
          const f=k/6;
          const y=-.72+f*.58;
          tube(44,t=>{
            const x=s*(.03+.92*t);
            const curve=.18*sin(Math.PI*t)-.08*t;
            const z=.16*cos(Math.PI*t*.7)-.08*f;
            return [x,y+curve,z];
          },k===0||k===6?.028:.014);
        }
        line([s*.95,-.80,-.02],[s*.95,-.22,-.10],.024);
      }
      line([0,-.72,.16],[0,-.14,.08],.032);

      // Three floating holographic glyph frames lifting cleanly above the open pages
      const tile=(cx,cy,w,h,z,tilt,lines)=>{
        const c=cos(tilt), s=sin(tilt);
        const pt=(dx,dy)=>[cx+dx*c-dy*s,cy+dx*s+dy*c,z];
        const corners=[pt(-w,-h),pt(w,-h),pt(w,h),pt(-w,h)];
        for(let i=0;i<4;i++)line(corners[i],corners[(i+1)%4],.022);
        for(const [a,b] of lines)line(pt(a[0],a[1]),pt(b[0],b[1]),.018);
      };
      // Left floating character tile
      tile(-.58,.40,.22,.22,.08,.12,[
        [[-.11,.08],[.11,.08]],[[-.11,-.02],[.07,-.02]],[[-.11,-.11],[.11,-.11]],
      ]);
      // Center elevated primary decoded glyph tile
      tile(0,.66,.26,.25,.18,0,[
        [[-.13,.09],[.13,.09]],[[0,.09],[0,-.12]],[[-.12,-.03],[.12,-.03]],[[-.09,-.12],[.09,-.12]],
      ]);
      // Right floating character tile
      tile(.58,.42,.22,.22,.06,-.12,[
        [[-.10,.09],[.10,.09]],[[-.10,-.01],[.10,-.01]],[[-.10,-.10],[.05,-.10]],
      ]);
      // Ascending luminous sequence ribbon & ordered beads flowing from the book spine across the 3 tiles
      tube(92,t=>{
        const x=-.56+1.12*t;
        const y=.08+.22*sin(Math.PI*t)+.08*sin(t*tau);
        return [x,y,.20*sin(Math.PI*t)];
      },.013);
      for(let i=0;i<5;i++){
        const t=i/4;
        const x=-.52+1.04*t;
        const y=.08+.22*sin(Math.PI*t)+.08*sin(t*tau);
        ellipse(x,y,.040,.040,0,.20*sin(Math.PI*t)+.04);
      }
      break;
    }
    case 'horizon':{
      // 早慧: Radiant 3D 8-point starburst lifting off a sweeping curved horizon with twin ascending light-wings.
      tube(150,t=>{
        const a=Math.PI*(.14+.72*t);
        return [1.14*cos(a),-.84+.44*sin(a),.14*sin(a)-.08];
      },t=>.016+.024*sin(Math.PI*t));
      tube(110,t=>{
        const a=Math.PI*(.20+.60*t);
        return [.92*cos(a),-.94+.34*sin(a),-.14];
      },.014);

      // Twin sweeping trajectory wings fanning outward and upward from the horizon
      for(const s of [-1,1]){
        tube(90,t=>[
          s*(.10+.94*t),
          -.34+.96*Math.pow(t,.85)+.14*sin(Math.PI*t),
          .14*sin(Math.PI*t),
        ],t=>.014+.030*sin(Math.PI*t));
        tube(72,t=>[
          s*(.18+.66*t),
          -.42+.62*t+.10*sin(Math.PI*t),
          -.12*sin(Math.PI*t),
        ],.015);
      }

      // Clean iconic 3D 8-point starburst centered high above the horizon
      const cy=.40;
      tube(160,t=>{const a=tau*t;return [.54*cos(a)**3,cy+.62*sin(a)**3,.12*sin(2*a)]},.030);
      tube(120,t=>{const a=tau*t+Math.PI/4;return [.36*cos(a)**3,cy+.36*sin(a)**3,-.10*cos(2*a)]},.021);
      line([0,-.42,.04],[0,cy+.62,.08],.022);
      line([-.56,cy,.06],[.56,cy,.06],.018);
      tube(110,t=>{const a=t*tau;return [.36*cos(a),cy+.11*sin(a),.22*sin(a)]},.015);
      ellipse(0,cy,.105,.105,0,.16);
      break;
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
  let disposed=false, visible=false, failed=Boolean(role&&!ROLE_PALETTES[role]), loading=false;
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
