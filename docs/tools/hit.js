/* 이 페이지가 열린 횟수만 셉니다. 이름, 생일, 입력한 값은 보내지 않습니다. */
(async()=>{const N='https://abacus.jasoncameron.dev/',S='yuna-number-note',g=p=>fetch(N+p,{cache:'no-store',credentials:'omit',referrerPolicy:'no-referrer',signal:AbortSignal.timeout?AbortSignal.timeout(6000):undefined}).then(r=>r.ok?r.json():r.status===404?{value:0}:Promise.reject()).then(j=>j.value||0);
const m=location.pathname.match(/\/tools\/(?:([a-z0-9-]+)\/)?(?:index\.html)?$/);if(!m||!/github\.io$/.test(location.hostname))return;const k='page-'+(m[1]||'home');let mine=0,seen=0;
try{mine=localStorage.getItem('yuna-owner')==='1';seen=sessionStorage.getItem(k)}catch(e){}
try{let n;if(mine||seen)n=await g(`get/${S}/${k}`);else{n=await g(`hit/${S}/${k}`);try{sessionStorage.setItem(k,1)}catch(e){}const d=new Date(Date.now()+324e5).toISOString().slice(0,10);g(`hit/${S}/day-${d}`).catch(()=>{})}
const p=document.createElement('p');p.textContent='조회 '+n.toLocaleString('ko-KR');p.style.cssText='margin:0;padding:14px 0 calc(14px + env(safe-area-inset-bottom));text-align:center;font-size:15px';(document.querySelector('footer .w')||[...document.querySelectorAll('main')].pop()||document.body).appendChild(p)}catch(e){}})();
