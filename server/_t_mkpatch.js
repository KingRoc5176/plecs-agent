// 生成 sch modify --patch-file 用的补丁：只改值与料号属性，不动几何
const fs = require('fs');

const specs = {
  R_RON: {
    manufacturer: 'YAGEO(国巨)',
    manufacturerId: 'RC0805FR-07270KL',
    supplierId: 'C137559',
    props: {
      Value: '270kΩ',
      'LCSC Part Name': '270kΩ ±1% 125mW',
      Description: '电阻类型:厚膜电阻;阻值:270kΩ;精度:±1%;功率:125mW;工作电压:150V;温度系数:±100ppm/℃;',
      Tolerance: '±1%',
      Datasheet: 'https://www.lcsc.com/product-detail/C137559.html'
    }
  },
  R_FB2: {
    manufacturer: 'Tyohm(幸亚电阻)',
    manufacturerId: 'RMC080511K1%N',
    supplierId: 'C270126',
    props: {
      Value: '11kΩ',
      'LCSC Part Name': '11kΩ ±1% 125mW',
      Description: '电阻类型:厚膜电阻;阻值:11kΩ;精度:±1%;功率:125mW;工作电压:150V;温度系数:±100ppm/℃;',
      Tolerance: '±1%',
      Datasheet: 'https://www.lcsc.com/product-detail/C270126.html'
    }
  },
  C_VCC: {
    manufacturer: 'TORCH(火炬)',
    manufacturerId: 'CC0805X7R25V475KN',
    supplierId: 'C54916811',
    props: {
      Value: '4.7uF',
      'LCSC Part Name': '4.7uF ±10% 25V',
      Description: '容值:4.7uF;精度:±10%;额定电压:25V;温度系数:X7R;',
      Tolerance: '±10%',
      'Voltage Rating': '25V',
      'Temperature Coefficient': 'X7R',
      Datasheet: 'https://www.lcsc.com/product-detail/C54916811.html'
    }
  },
  C_COMP2: {
    manufacturer: 'CCTC(三环)',
    manufacturerId: 'TCC0805COG331J500BT',
    supplierId: 'C282701',
    props: {
      Value: '330pF',
      'LCSC Part Name': '330pF ±5% 50V',
      Description: '容值:330pF;精度:±5%;额定电压:50V;温度系数:C0G;',
      Tolerance: '±5%',
      'Voltage Rating': '50V',
      'Temperature Coefficient': 'C0G',
      Datasheet: 'https://www.lcsc.com/product-detail/C282701.html'
    }
  }
};

for (const [des, s] of Object.entries(specs)) {
  const patch = {
    manufacturer: s.manufacturer,
    manufacturerId: s.manufacturerId,
    supplier: 'LCSC',
    supplierId: s.supplierId,
    customAttributes: s.props
  };
  const f = `_t_patch_${des}.json`;
  fs.writeFileSync(f, JSON.stringify(patch, null, 2) + '\n', 'utf8');
  console.log(f, fs.statSync(f).size, 'bytes');
}
