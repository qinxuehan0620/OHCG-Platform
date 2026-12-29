'use strict';

// OpenHarmony API 12 project assembler. This module writes all build files,
// resources, ArkTS entries, form configuration, and generation manifests.

const path = require('node:path');
const fs = require('node:fs/promises');
const { sha256, stableJson, writeText, jsonText } = require('./util');

const BUILTIN_FILES = Object.freeze({
  'AppScope/app.json5': `{
  "app": {
    "bundleName": "com.ohcg.generated",
    "vendor": "ohcg",
    "versionCode": 1000000,
    "versionName": "1.0.0",
    "icon": "$media:app_icon",
    "label": "$string:app_name"
  }
}
`,
  'AppScope/resources/base/element/string.json': `{
  "string": [{ "name": "app_name", "value": "OHCG 遥测服务卡片" }]
}
`,
  'entry/src/main/module.json5': `{
  "module": {
    "name": "entry",
    "type": "entry",
    "description": "$string:module_desc",
    "mainElement": "EntryAbility",
    "deviceTypes": ["default"],
    "deliveryWithInstall": true,
    "installationFree": false,
    "pages": "$profile:main_pages",
    "abilities": [{
      "name": "EntryAbility",
      "srcEntry": "./ets/entryability/EntryAbility.ets",
      "description": "$string:EntryAbility_desc",
      "icon": "$media:app_icon",
      "label": "$string:app_name",
      "startWindowIcon": "$media:app_icon",
      "startWindowBackground": "$color:start_window_background",
      "exported": true,
      "skills": [{
        "entities": ["entity.system.home"],
        "actions": ["action.system.home"]
      }]
    }],
    "extensionAbilities": [{
      "name": "TelemetryWidget",
      "srcEntry": "./ets/widget/TelemetryWidget.ets",
      "label": "$string:widget_label",
      "type": "form",
      "exported": true,
      "metadata": [{ "name": "ohos.extension.form", "resource": "$profile:widget_profile" }]
    }]
  }
}
`,
  'entry/src/main/resources/base/element/string.json': `{
  "string": [
    { "name": "app_name", "value": "OHCG 遥测服务卡片" },
    { "name": "module_desc", "value": "由 OHCG 生成的 OpenHarmony 服务卡片工程" },
    { "name": "EntryAbility_desc", "value": "遥测卡片预览入口" },
    { "name": "widget_label", "value": "航天遥测监视卡片" }
  ]
}
`,
  'entry/src/main/resources/base/element/color.json': `{
  "color": [{ "name": "start_window_background", "value": "#F3F4F6" }]
}
`,
  'entry/src/main/resources/base/profile/main_pages.json': `{
  "src": ["pages/Index"]
}
`,
  'entry/src/main/resources/base/profile/widget_profile.json': `{
  "forms": [
    {
      "name": "TelemetryWidget",
      "displayName": "航天遥测监视卡片",
      "description": "生成的遥测参数监视服务卡片",
      "src": "./ets/widget/TelemetryCard.ets",
      "uiSyntax": "arkts",
      "window": { "designWidth": 720, "autoDesignWidth": true },
      "defaultDimension": "2*2",
      "supportDimensions": ["2*2", "2*4", "4*4"],
      "updateEnabled": false,
      "scheduledUpdateTime": "00:00",
      "isDefault": true
    }
  ]
}
`,
  'entry/src/main/ets/entryability/EntryAbility.ets': `import { UIAbility } from '@kit.AbilityKit';
import { window } from '@kit.ArkUI';

export default class EntryAbility extends UIAbility {
  onWindowStageCreate(windowStage: window.WindowStage): void {
    windowStage.loadContent('pages/Index');
  }
}
`,
  'entry/src/main/ets/pages/Index.ets': `@Entry
@Component
struct Index {
  build() {
    Column() {
      Text('OHCG 遥测服务卡片工程已生成')
        .fontSize(18)
        .fontWeight(FontWeight.Medium)
    }
    .width('100%')
    .height('100%')
    .justifyContent(FlexAlign.Center)
    .backgroundColor('#F3F4F6')
  }
}
`,
  'entry/src/main/resources/base/media/app_icon.svg': `<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96"><rect width="96" height="96" rx="20" fill="#0B1F3A"/><circle cx="48" cy="48" r="27" fill="none" stroke="#42D3FF" stroke-width="5"/><path d="M20 48h56M48 20v56" stroke="#42D3FF" stroke-width="3"/><circle cx="48" cy="48" r="6" fill="#FFB84D"/></svg>`,
  'hvigor/hvigor-config.json5': `{
  "modelVersion": "5.0.0",
  "dependencies": {},
  "execution": {},
  "logging": {},
  "debugging": {},
  "nodeOptions": {}
}
`,
  'hvigor/hvigor-wrapper.js': '',
  'hvigorfile.ts': "import { appTasks } from '@ohos/hvigor-ohos-plugin';\n\nexport default { system: appTasks };\n",
  'entry/hvigorfile.ts': "import { hapTasks } from '@ohos/hvigor-ohos-plugin';\n\nexport default { system: hapTasks };\n",
  'entry/build-profile.json5': "{\n  \"apiType\": \"stageMode\",\n  \"buildOption\": {},\n  \"targets\": [{ \"name\": \"default\" }]\n}\n",
  'entry/oh-package.json5': "{\n  \"name\": \"entry\",\n  \"version\": \"1.0.0\",\n  \"description\": \"OHCG generated entry module\",\n  \"dependencies\": {}\n}\n"
});

function safeArkString(value) { return JSON.stringify(String(value ?? '')).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029'); }

function makeComponentCode(component, binding, index, template) {
  const title = safeArkString(component.name || binding.name || component.type);
  const unit = safeArkString(binding.unit || '');
  const paramId = safeArkString(binding.paramId || '');
  const label = `${title} (${paramId})`;
  const source = template ? template.source : '';
  if (source.trim()) return source;
  return `  Column() {\n    Text(${safeArkString(label)}).fontSize(12).fontColor('#64748B')\n    Text('-- ${unit}').fontSize(18).fontWeight(FontWeight.Medium)\n  }\n  .padding(8)\n  .backgroundColor('#FFFFFF')\n  .borderRadius(8)`;
}

class ProjectAssembler {
  constructor(renderer) { this.renderer = renderer; }

  async assemble({ outputDirectory, projectId, spec, dictionary, matches, templateVersion }) {
    const root = path.resolve(outputDirectory);
    await fs.mkdir(root, { recursive: true });
    for (const [relative, content] of Object.entries(BUILTIN_FILES)) await writeText(root, relative, content);

    const components = [];
    let matchIndex = 0;
    for (let cardIndex = 0; cardIndex < spec.cards.length; cardIndex += 1) {
      const card = spec.cards[cardIndex];
      for (let componentIndex = 0; componentIndex < card.components.length; componentIndex += 1) {
        const component = card.components[componentIndex];
        const binding = component.binding || {};
        const match = matches[matchIndex++];
        const param = (dictionary.params || []).find((item) => item.paramId === binding.paramId) || {};
        const source = match && match.template ? this.renderer.render(match.template, { component, binding, param }) : '';
        components.push({ component, binding, param, match, source, cardIndex, componentIndex });
      }
    }

    const viewBlocks = components.map(({ component, binding, param, match, source }, index) => {
      const safeSource = source.trim() ? source.trim().split('\n').map((line) => `    ${line}`).join('\n') : makeComponentCode(component, { ...binding, name: param.name, unit: param.unit }, index, null);
      return `  // ${component.id}: ${component.type}${match && match.degraded ? ` (降级为 ${match.actualType})` : ''}\n${safeSource}`;
    }).join('\n\n');
    const extensionSource = `import { FormExtensionAbility, formBindingData } from '@kit.FormKit';
import { Want } from '@kit.AbilityKit';

export default class TelemetryWidget extends FormExtensionAbility {
  onAddForm(want: Want): formBindingData.FormBindingData {
    return formBindingData.createFormBindingData({ generatedAt: new Date().toISOString() });
  }

  onUpdateForm(formId: string): void {
    // 遥测数据由端侧运行时接收；服务卡片按系统调度刷新。
  }
}
`;
    const cardSource = `@Entry
@Component
struct TelemetryCard {
  @State refreshCounter: number = 0;

  build() {
    Column() {
      Text('航天遥测监视').fontSize(16).fontWeight(FontWeight.Bold).fontColor('#0B1F3A')
      Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween }) {
${viewBlocks || `        Text('当前卡片尚未配置组件').fontSize(14)`}
      }
      .width('100%')
      .padding(8)
      Text(${safeArkString(`描述版本 ${spec.specVersion} · 模板 ${templateVersion || 'current'}`)})
        .fontSize(10).fontColor('#64748B')
    }
    .width('100%')
    .padding(12)
    .backgroundColor('#F3F4F6')
  }
}
`;
    await writeText(root, 'entry/src/main/ets/widget/TelemetryWidget.ets', extensionSource);
    await writeText(root, 'entry/src/main/ets/widget/TelemetryCard.ets', cardSource);
    await writeText(root, 'entry/src/main/ets/widget/CardView.ets', `export const CARD_SPEC_VERSION: string = ${safeArkString(spec.specVersion)};\nexport const CARD_COMPONENT_COUNT: number = ${components.length};\n`);
    await writeText(root, 'entry/src/main/ets/common/TelemetryTypes.ets', `export interface TelemetryFrame {\n  frameCount: number;\n  timestamp: string;\n  values: Record<string, number>;\n}\n`);

    const configuration = {
      specVersion: spec.specVersion, sdkVersion: '12', cards: spec.cards,
      globalPolicy: spec.globalPolicy || { defaultRefresh: 5, fallback: 'text' },
      parameterDictionaryVersion: dictionary.version || 'unversioned'
    };
    await writeText(root, 'entry/src/main/resources/rawfile/card-spec.json', jsonText(configuration));
    await writeText(root, 'entry/src/main/resources/rawfile/param-dict.json', jsonText(dictionary));
    await writeText(root, 'entry/src/main/resources/rawfile/style-tokens.json', jsonText(require('./constants').DEFAULT_TOKENS));
    await writeText(root, 'build-profile.json5', `{
  "app": { "signingConfigs": [], "products": [{ "name": "default", "compileSdkVersion": 12, "compatibleSdkVersion": 12, "targetSdkVersion": 12, "runtimeOS": "OpenHarmony" }] },
  "modules": [{ "name": "entry", "srcPath": "./entry", "targets": [{ "name": "default" }] }]
}
`);
    await writeText(root, 'oh-package.json5', `{
  "modelVersion": "5.0.0",
  "description": "OHCG generated OpenHarmony API 12 service-card project",
  "version": "1.0.0",
  "name": "ohcg-generated-card",
  "dependencies": {},
  "devDependencies": { "@ohos/hvigor-ohos-plugin": "5.0.0" }
}
`);
    await writeText(root, 'README.md', `# OHCG 生成工程\n\n- 目标平台：OpenHarmony 4.0 / API 12\n- 卡片描述版本：${spec.specVersion}\n- 模板版本：${templateVersion || 'current'}\n- 工程由 OHCG 生成。请在匹配版本的 DevEco Studio 中打开工程、配置签名后编译安装。\n- 端侧遥测接收由运行时服务负责；卡片界面不在后台直接建立长连接。\n- 本生成服务不调用 DevEco Studio/Hvigor 命令行。\n`);

    const files = [];
    async function walk(directory, prefix = '') {
      const entries = (await fs.readdir(directory, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name));
      for (const entry of entries) {
        const fullPath = path.join(directory, entry.name);
        const relative = prefix ? `${prefix}/${entry.name}` : entry.name;
        if (entry.isDirectory()) await walk(fullPath, relative);
        else {
          const content = await fs.readFile(fullPath);
          files.push({ path: relative, size: content.length, sha256: sha256(content) });
        }
      }
    }
    await walk(root);
    const checksum = sha256(stableJson(files.map(({ path: itemPath, sha256: digest }) => ({ path: itemPath, sha256: digest }))));
    const manifest = {
      projectId, specVersion: spec.specVersion, sdkVersion: '12', templateVersion: templateVersion || 'current',
      generatedAt: new Date().toISOString(), checksum, files,
      templates: matches.map((match) => ({ templateId: match.template && match.template.templateId, componentType: match.actualType, degraded: match.degraded, reason: match.reason, checksum: match.template && match.template.checksum }))
    };
    await writeText(root, 'manifest.json', jsonText(manifest));
    return { root, manifest, checksum };
  }
}

module.exports = { ProjectAssembler, BUILTIN_FILES };
