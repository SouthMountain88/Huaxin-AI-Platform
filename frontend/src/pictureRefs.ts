export interface RefFile { id:string; name:string; available:boolean }
export const isPicture = (f: {name:string}) => /\.(png|jpe?g|webp)$/i.test(f.name)

// Stored in message order. Explicit selections last for a single submission.
export function chooseHistory(files: RefFile[], prompt:string, pending:number, images:number, manual:string[] | null) {
  const pictures=files.filter(isPicture)
  const live=pictures.filter(f=>f.available)
  const ids=new Set<string>()
  const add=(f?:RefFile)=>{if(f?.available) ids.add(f.id)}
  const result=(error='')=>({ids:[...ids],error})
  if(manual!==null) {
    for(const id of manual) add(files.find(f=>f.id===id))
    return result()
  }
  const q=prompt.trim()
  const compare=/对比|比较|区别|异同|不同之处/.test(q)
  const ordinals=[...q.matchAll(/(?:第|图)\s*(\d+|[一二两三四五六七八九十])\s*(?:张|幅|个图|图)?/g)]
  for(const m of ordinals){
    if(!/图|张|幅/.test(m[0]) || /第\s*\d+\s*页/.test(m[0])) continue
    const n=Number(m[1]) || '零一二三四五六七八九十'.indexOf(m[1].replace('两','二'))
    if(images && !(images===1 && compare) && !/历史|之前|以前|最早|原来/.test(q)) continue
    if(!pictures[n-1]?.available) return result('未找到指定历史图片，请在对话附件中选择')
    add(pictures[n-1])
  }
  const named=live.filter(f=>q.includes(f.name) && !live.some(other=>other.name!==f.name && other.name.endsWith(f.name) && q.includes(other.name)))
  if(new Set(named.map(f=>f.name)).size!==named.length) return result('存在同名历史图片，请在对话附件中选择')
  named.forEach(add)
  if(/最早|最初|第一张/.test(q) && /图|张/.test(q) && !images) add(pictures[0])
  const previous=/上一张|上张|上图|上一幅|之前的图|上一轮.{0,4}图|最后一张|最近一张/.test(q)
  if(previous) {
    if(!pictures.at(-1)?.available) return result('上一张图不可用，请上传或手动选择')
    add(pictures.at(-1))
  }
  if(compare && /图|张|照片|截图/.test(q) && images<2 && ids.size+images<2){
    for(const f of live.slice().reverse()){
      add(f)
      if(ids.size+images>=2) break
    }
    if(ids.size+images<2) return result('请再上传图片或选择要对比的历史图片')
  }
  if(!ids.size && !images && /这张|那张|图中|图片|截图|照片|这幅|什么颜色|哪个方向|图里|左侧图形|右侧图形/.test(q)) add(live.at(-1))

  if(!pending && (!ids.size || /文档|文件|手册|PDF|表格/i.test(q))){
    const docs=files.filter(f=>f.available && !isPicture(f))
    if(docs.length+ids.size>5) return result('可引用资料较多，请选择本轮需要的附件')
    docs.forEach(add)
  }
  return result()
}
