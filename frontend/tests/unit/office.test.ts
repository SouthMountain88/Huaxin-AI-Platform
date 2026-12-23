import { expect,test } from 'vitest'
import {deploymentNotice} from '../../src/office'
test('部署属性由授权目录提供，未知保持敏感信息警告',()=>{
  expect(deploymentNotice('internal')).toBe('内部部署模型 · 问答及处理后的附件保存在本人历史，可删除对话清除')
  expect(deploymentNotice('external')).toBe('非内部模型 · 请勿输入敏感信息 · 问答及处理后的附件保存在本人历史，可删除对话清除')
  expect(deploymentNotice()).toBe(deploymentNotice('external'))
})
