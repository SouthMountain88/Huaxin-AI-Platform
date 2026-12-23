import {it,expect} from 'vitest'
import {chooseHistory} from '../../src/pictureRefs'
const files=Array.from({length:8},(_,i)=>({name:'file'+i+'.png',id:String(i),available:true}))
const choose=(q:string,n=0,manual:string[]|null=null)=>chooseHistory(files,q,n,n,manual)
it('new B leaves A in history',()=>expect(choose('描述这张图',1).ids).toEqual([]))
it('five new images',()=>expect(choose('对比这五张图',5).ids).toEqual([]))
it('plain text',()=>expect(choose('简单介绍公司').ids).toEqual([]))
it('previous',()=>expect(choose('上一张图片').ids).toEqual(['7']))
it('older plus latest',()=>expect(choose('对比第一张和上一张图').ids).toEqual(['0','7']))
it('explicit pair',()=>expect(choose('第2张和第6张图对比').ids).toEqual(['1','5']))
it('manual override',()=>expect(choose('上一张图片',0,['2','2','4']).ids).toEqual(['2','4']))
it('name',()=>expect(choose('file3.png 是什么颜色').ids).toEqual(['3']))
it('unavailable',()=>expect(choose('第9张图片').error).toBeTruthy())
it('fresh conversation',()=>expect(chooseHistory([], '这张图',0,0,null).ids).toEqual([]))

it('new image compared to first',()=>expect(choose('对比这张和第一张图',1).ids).toEqual(['0']))
it('missing latest must not substitute another',()=>expect(chooseHistory([...files,{name:'missing.png',id:'8',available:false}],'上一张图',0,0,null).error).toBeTruthy())
