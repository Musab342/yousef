#!/usr/bin/env node
// Tarsheeh: generate a narrated "how to apply your visibility plan" video for one client.
// Usage:
//   node make.mjs --url https://tarsheeh-core.tarsheeh-sa.workers.dev/p/<token> --name رائد [--gender f] [--skip headline,about] [--out video.mp4]
//   node make.mjs --json cv.json --name رائد ...   |   node make.mjs --html saved-plan.html ...
// Needs: node 18+, playwright (chromium), ffmpeg/ffprobe, ElevenLabs key in ELEVENLABS_API_KEY (or a proxy that injects it).
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const HERE = path.dirname(fileURLToPath(import.meta.url));
const VOICE = process.env.TARSHEEH_VOICE_ID || 'zhVs7gPm7IjLzqtwu2gb'; // "Musab PRO - Tarsheeh"
const FPS = 30, LEAD = 0.35, TAIL = 0.75;

// ---------- args ----------
const args = {};
for (let i = 2; i < process.argv.length; i++) {
  const a = process.argv[i];
  if (a.startsWith('--')) { const k = a.slice(2); const v = process.argv[i + 1] && !process.argv[i + 1].startsWith('--') ? process.argv[++i] : true; args[k] = v; }
}
if (!args.url && !args.json && !args.html) { console.error('Give --url <plan link>, --html <saved plan page> or --json <cv.json>'); process.exit(1); }
const FEM = args.gender === 'f';
const g = (m, f) => (FEM ? f : m);
const skip = new Set(String(args.skip || '').split(',').map(s => s.trim()).filter(Boolean));

// ---------- load client plan ----------
const unesc = s => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');
function parsePlanHtml(html) {
  const d = { name: '', headline: '', about: '', experience: [], skills_top: [], skills_more: [] };
  const hm = html.match(/<header><div>أهلًا ([^<·]*)·/); if (hm) d.name = unesc(hm[1]).trim();
  const re = /<div class="b"><div class="t"><b>([\s\S]*?)<\/b><button[^>]*>[^<]*<\/button><\/div><p class="n">([\s\S]*?)<\/p><textarea id="(\w+)"[^>]*>([\s\S]*?)<\/textarea>/g;
  let m;
  while ((m = re.exec(html))) {
    const [, , note, id, raw] = m; const text = unesc(raw);
    if (id === 'h') d.headline = text.trim();
    else if (id === 'a') d.about = text.trim();
    else if (/^e\d+$/.test(id)) {
      const k = text.indexOf('\n\n'); const title = (k < 0 ? text : text.slice(0, k)).trim(); const description = k < 0 ? '' : text.slice(k + 2).trim();
      const cm = unesc(note).match(/الوظيفة \(([\s\S]*)\) ←/);
      d.experience.push({ title, company: cm ? cm[1].trim() : '', description });
    } else if (id === 's1') d.skills_top = text.split('\n').map(s => s.trim()).filter(Boolean);
    else if (id === 's2') d.skills_more = text.split('\n').map(s => s.trim()).filter(Boolean);
  }
  return d;
}
async function loadData() {
  if (args.json) {
    const j = JSON.parse(fs.readFileSync(args.json, 'utf8')); const p = j.profile || j;
    return { name: j.name || p.name || '', headline: p.headline || '', about: p.about || '', experience: p.experience || [], skills_top: p.skills_top || [], skills_more: p.skills_more || [] };
  }
  let html;
  if (args.html) html = fs.readFileSync(args.html, 'utf8');
  else html = execFileSync('curl', ['-sS', '--fail', '-L', args.url], { maxBuffer: 32 << 20 }).toString();
  const d = parsePlanHtml(html);
  if (!d.experience.length && !d.skills_top.length) throw new Error('could not read the plan page (layout changed?)');
  return d;
}

// ---------- narration (explicit chunks = subtitle lines = animation cues) ----------
const firstCo = s => String(s || '').split(/;|\||،/)[0].trim();
function buildScenes(D, name) {
  const S = [];
  const doHead = !skip.has('headline') && D.headline, doAbout = !skip.has('about') && D.about;
  const doExp = !skip.has('experience') && D.experience.length, doSkills = !skip.has('skills') && D.skills_top.length;
  const doMore = doSkills && D.skills_more.length;
  const partsAr = [doHead && 'الهيدلاين', doAbout && 'النبذة', doExp && 'الخبرات', doSkills && 'المهارات'].filter(Boolean);
  const parts = [doHead && 'Headline', doAbout && 'About', doExp && 'الخبرات', doSkills && 'المهارات'].filter(Boolean);
  const joinAr = a => a.length < 2 ? a.join('') : a.slice(0, -1).join('، ') + ' و' + a[a.length - 1];
  S.push({ kind: 'intro', parts, chunks: [`هلا ${name}!`, 'في هالمقطع بنطبّق خطة تحسين الظهور على حسابك في لينكدإن،', `${joinAr(partsAr)}،`, 'خطوة بخطوة.'] });
  S.push({ kind: 'file', chunks: ['الملف مقسوم بطاقات.', g('فوق كل بطاقة مكتوب وين تروح،', 'فوق كل بطاقة مكتوب وين تروحين،'), 'وفيها زر نسخ.', g('تضغط نسخ،', 'تضغطين نسخ،'), g('وتروح للمكان وتلصق.', 'وتروحين للمكان وتلصقين.'), 'بس كذا.'] });
  const profSteps = [doHead, doAbout].filter(Boolean).length; let ps = 0;
  if (doHead) S.push({ kind: 'headline', label: `${++ps} من ${profSteps}`, chunks: ['نبدأ بالهيدلاين، السطر اللي تحت اسمك.', g('اضغط القلم اللي جنب صورتك،', 'اضغطي القلم اللي جنب صورتك،'), g('وانسخ بطاقة Headline من الملف،', 'وانسخي بطاقة Headline من الملف،'), g('والصقها مكان القديم،', 'والصقيها مكان القديم،'), g('واحفظ.', 'واحفظي.')] });
  if (doAbout) S.push({ kind: 'about', label: `${++ps} من ${profSteps}`, chunks: [doHead ? 'بعدها النبذة، قسم About.' : 'نبدأ بالنبذة، قسم About.', g('اضغط القلم اللي في القسم،', 'اضغطي القلم اللي في القسم،'), g('وانسخ بطاقة About كاملة،', 'وانسخي بطاقة About كاملة،'), g('والصقها مكان النبذة القديمة،', 'والصقيها مكان النبذة القديمة،'), g('واحفظ.', 'واحفظي.')] });
  if (doExp) {
    S.push({ kind: 'openExp', chunks: [profSteps ? 'الحين الخبرات.' : g('افتح بروفايلك.', 'افتحي بروفايلك.'), g('انزل لقسم Experience،', 'انزلي لقسم Experience،'), g('واضغط القلم اللي جنب العنوان.', 'واضغطي القلم اللي جنب العنوان.')] });
    D.experience.forEach((e, i) => {
      const n = i + 1, co = firstCo(e.company) || `الخبرة رقم ${n}`;
      if (i === 0) S.push({ kind: 'exp', i, of: D.experience.length, full: true, chunks: [`نبدأ بوظيفة ${co}.`, g('اضغط القلم عليها.', 'اضغطي القلم عليها.'), g('ارجع للملف،', 'ارجعي للملف،'), g(`وانسخ بطاقة Experience ${n}،`, `وانسخي بطاقة Experience ${n}،`), g('والصقها في خانة Description.', 'والصقيها في خانة Description.'), 'أول سطر في النص هو المسمى الجديد،', g('قصّه وحطه في خانة Title مكان المسمى القديم.', 'قصّيه وحطيه في خانة Title مكان المسمى القديم.'), g('وبعدها اضغط Save.', 'وبعدها اضغطي Save.')] });
      else S.push({ kind: 'exp', i, of: D.experience.length, full: false, chunks: [`نفس الخطوات مع وظيفة ${co}.`, g('افتحها،', 'افتحيها،'), g(`والصق بطاقة Experience ${n} في الوصف،`, `والصقي بطاقة Experience ${n} في الوصف،`), g('وانقل أول سطر للمسمى،', 'وانقلي أول سطر للمسمى،'), g('واحفظ.', 'واحفظي.')] });
    });
  }
  if (doSkills) {
    const cnt = D.skills_top.length === 5 ? 'الخمس' : 'البقية';
    S.push({ kind: 'skills', chunks: ['الحين المهارات.', g('انزل لقسم Skills،', 'انزلي لقسم Skills،'), g('واضغط علامة الزائد،', 'واضغطي علامة الزائد،'), g('واكتب أول مهارة من بطاقة Top skills،', 'واكتبي أول مهارة من بطاقة Top skills،'), g('واخترها من الاقتراحات،', 'واختاريها من الاقتراحات،'), g('واحفظ.', 'واحفظي.'), g(`وكرّرها مع ${cnt} كلها.`, `وكرّريها مع ${cnt} كلها.`)] });
    S.push({ kind: 'top', chunks: [g('وعشان تثبّتها كـ Top skills:', 'وعشان تثبّتينها كـ Top skills:'), g('افتح تعديل قسم About،', 'افتحي تعديل قسم About،'), g('وتحت بتلقى خانة Top skills.', 'وتحت بتلقين خانة Top skills.'), g('أضف فيها نفس المهارات،', 'أضيفي فيها نفس المهارات،'), g('واحفظ.', 'واحفظي.')] });
  }
  if (doMore) S.push({ kind: 'more', chunks: ['وآخر شي،', 'بطاقة Skills الباقي.', g('أضفها بنفس الطريقة في قسم Skills،', 'أضيفيها بنفس الطريقة في قسم Skills،'), g('وإذا لقيت مهارة موجودة عندك من قبل،', 'وإذا لقيتي مهارة موجودة عندك من قبل،'), g('تخطّاها.', 'تخطّيها.')] });
  const checks = [doHead && 'الـ Headline الجديد', doAbout && 'النبذة الجديدة', doExp && (D.experience.length > 1 ? `الخبرات (${D.experience.length}): المسمى والوصف` : 'الخبرة: المسمى والوصف'), doSkills && 'Top skills مثبّتة', doMore && 'باقي المهارات مضافة'].filter(Boolean);
  S.push({ kind: 'outro', checks, chunks: ['وبكذا حسابك صار يحكي قصتك صح.', g('لو وقفت عند أي خطوة،', 'لو وقفتي عند أي خطوة،'), g('راسلنا على الواتساب.', 'راسلينا على الواتساب.'), `بالتوفيق يا ${name}!`] });
  return S;
}

// ---------- TTS with timestamps (cached) ----------
const CACHE = path.join(HERE, '.cache'); fs.mkdirSync(CACHE, { recursive: true });
async function tts(chunks) {
  const text = chunks.join(' ');
  const key = crypto.createHash('sha1').update(VOICE + '|' + text).digest('hex').slice(0, 16);
  const mp3 = path.join(CACHE, key + '.mp3'), js = path.join(CACHE, key + '.json');
  if (!fs.existsSync(mp3)) {
    const body = { text, model_id: 'eleven_multilingual_v2', voice_settings: { stability: 0.5, similarity_boost: 0.8, style: 0.15, use_speaker_boost: true } };
    let d;
    for (let a = 0; a < 4 && !d; a++) {
      try {
        const r = execFileSync('curl', ['-sS', '--fail-with-body', '-X', 'POST', `https://api.elevenlabs.io/v1/text-to-speech/${VOICE}/with-timestamps?output_format=mp3_44100_128`, '-H', `xi-api-key: ${process.env.ELEVENLABS_API_KEY || 'proxy'}`, '-H', 'content-type: application/json', '--data-binary', '@-'], { input: JSON.stringify(body), maxBuffer: 64 << 20 });
        d = JSON.parse(r.toString());
      } catch (e) { if (a === 3) throw new Error('ElevenLabs: ' + String(e.stdout || e.message).slice(0, 300)); await new Promise(r => setTimeout(r, 1500 * (a + 1))); }
    }
    fs.writeFileSync(mp3, Buffer.from(d.audio_base64, 'base64')); fs.writeFileSync(js, JSON.stringify(d.alignment));
  }
  const al = JSON.parse(fs.readFileSync(js, 'utf8')); const st = al.character_start_times_seconds; const said = al.characters.join('');
  const dur = Number(execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', mp3]).toString());
  let pos = 0; const out = [];
  for (const c of chunks) {
    let k = said === text ? pos : said.indexOf(c.slice(0, 8), Math.max(0, pos - 3)); if (k < 0) k = pos;
    out.push({ text: c, start: st[Math.min(k, st.length - 1)] || 0 }); pos = k + c.length + 1;
  }
  return { mp3, dur, chunks: out };
}

// ---------- main ----------
const D = await loadData();
const name = args.name || String(D.name || '').split(/\s+/)[0] || '';
if (args['full-name']) D.name = args['full-name'];
const scenes = buildScenes(D, name);
console.log(`client: ${D.name} | exp ${D.experience.length} | top ${D.skills_top.length} | more ${D.skills_more.length} | scenes ${scenes.length}`);
const timing = [];
for (const s of scenes) { const t = await tts(s.chunks); timing.push(t); process.stdout.write('.'); }
console.log(' voice ready');

const out = path.resolve(args.out || `guide-${(D.name || 'client').replace(/[^\w؀-ۿ]+/g, '_')}.mp4`);
const work = fs.mkdtempSync(path.join(CACHE, 'job-'));
// audio track
let t = 0; const ins = [], fl = [];
timing.forEach((s, i) => { ins.push('-i', s.mp3); const ms = Math.round((t + LEAD) * 1000); fl.push(`[${i}]adelay=${ms}|${ms}[a${i}]`); t += LEAD + s.dur + TAIL; });
fl.push(timing.map((_, i) => `[a${i}]`).join('') + `amix=inputs=${timing.length}:normalize=0,loudnorm=I=-16:TP=-1.5[out]`);
const voice = path.join(work, 'voice.m4a');
execFileSync('ffmpeg', ['-v', 'error', '-y', ...ins, '-filter_complex', fl.join(';'), '-map', '[out]', '-ar', '44100', voice]);

// page
const tpl = fs.readFileSync(path.join(HERE, 'template.html'), 'utf8');
const inject = `<script>window.DATA=${JSON.stringify(D)};window.SCENES=${JSON.stringify(scenes)};window.TIMING=${JSON.stringify(timing.map(x => ({ dur: x.dur, chunks: x.chunks })))};window.G=${JSON.stringify(FEM ? 'f' : 'm')};</script>`;
const page = path.join(work, 'page.html'); fs.writeFileSync(page, tpl.replace('<!--DATA-->', inject));

const { chromium } = require('playwright');
const browser = await chromium.launch(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {});
const pg = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
await pg.goto('file://' + page); await pg.evaluate(() => document.fonts.ready); await pg.waitForTimeout(600);
const total = await pg.evaluate(() => window.TOTAL); const n = Math.ceil(total * FPS);
if (args.preview) { // --preview 3,20,40  → PNG stills only
  for (const s of String(args.preview).split(',').map(Number)) { await pg.evaluate(x => render(x), s); await pg.screenshot({ path: out.replace(/\.mp4$/, '') + `_${s}.png` }); }
  await browser.close(); console.log('previews written'); process.exit(0);
}
const fdir = path.join(work, 'frames'); fs.mkdirSync(fdir);
for (let f = 0; f < n; f++) {
  await pg.evaluate(x => render(x), f / FPS);
  await pg.screenshot({ path: path.join(fdir, `f${String(f).padStart(5, '0')}.jpg`), type: 'jpeg', quality: 92 });
  if (f % 300 === 0) console.log(`frames ${f}/${n}`);
}
await browser.close();
console.log('encoding…');
execFileSync('ffmpeg', ['-v', 'error', '-y', '-framerate', String(FPS), '-i', path.join(fdir, 'f%05d.jpg'), '-i', voice, '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k', '-shortest', '-movflags', '+faststart', out], { stdio: 'inherit' });
fs.rmSync(work, { recursive: true, force: true });
console.log(`\ndone: ${out} (${total.toFixed(1)}s)`);
