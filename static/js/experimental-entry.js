/* Position the original home buttons on the four projected sign faces. */
(() => {
    'use strict';

    // BEGIN generated scene geometry
    const geometry = {"wide":{"width":960,"height":540,"controls":{"multiplayer":[[533.18,90.14],[860.36,92.56],[853.24,167.9],[532.21,163.72]],"story":[[718.74,230.45],[856.97,224.85],[873.74,338.75],[726.39,343.21]],"training":[[444.39,411.11],[624.46,416.92],[622.59,464.78],[444.85,458.4]],"leisure":[[744.23,406.46],[918.39,411.89],[920.24,481.0],[744.47,474.61]]},"avatar":{"x":273,"y":351.52,"ground":409,"width":121},"shadow":{"eyeHeight":1.1,"focalLength":1030,"basis":[[0.9966373868180366,0,0.08193850863004093],[-0.021207246560751847,0.9659258262890683,0.2579487367697158],[-0.07914652165336623,-0.25881904510252074,0.9626777913727897]],"light":[0.46,0.37],"receiverMask":"data:image/svg+xml,%3Csvg%20xmlns=%22http://www.w3.org/2000/svg%22%20viewBox=%220%200%20960%20540%22%20preserveAspectRatio=%22none%22%3E%3Cmask%20id=%22desk%22%20maskUnits=%22userSpaceOnUse%22%20mask-type=%22luminance%22%20x=%220%22%20y=%220%22%20width=%22960%22%20height=%22540%22%3E%3Cpolygon%20points=%22-9.74,291.33%201079.16,317.27%201435.78,542.66%20-360.38,471.89%22%20fill=%22white%22%20/%3E%3Cpolygon%20points=%22544.82,315.53%20545.48,306.3%20550.04,41.08%20549.48,42.57%22%20/%3E%3Cpolygon%20points=%22513.79,314.76%20544.82,315.53%20549.48,42.57%20516.21,42.45%22%20/%3E%3Cpolygon%20points=%22516.21,42.45%20549.48,42.57%20550.04,41.08%20517.79,40.97%22%20/%3E%3Cpolygon%20points=%22552.28,319.59%20552.93,305.76%20553.15,294.46%20552.5,307.83%22%20/%3E%3Cpolygon%20points=%22505.46,318.42%20552.28,319.59%20552.5,307.83%20505.54,306.7%22%20/%3E%3Cpolygon%20points=%22505.54,306.7%20552.5,307.83%20553.15,294.46%20508.18,293.42%22%20/%3E%3Cpolygon%20points=%22830.87,322.58%20823.15,312.95%20847.6,42.16%20856.67,43.72%22%20/%3E%3Cpolygon%20points=%22830.87,322.58%20863.43,323.39%20891.71,43.85%20856.67,43.72%22%20/%3E%3Cpolygon%20points=%22856.67,43.72%20891.71,43.85%20881.51,42.28%20847.6,42.16%22%20/%3E%3Cpolygon%20points=%22826.03,326.42%20814.84,312.02%20815.85,300.51%20827.12,314.44%22%20/%3E%3Cpolygon%20points=%22826.03,326.42%20875.19,327.65%20876.45,315.62%20827.12,314.44%22%20/%3E%3Cpolygon%20points=%22827.12,314.44%20876.45,315.62%20862.98,301.6%20815.85,300.51%22%20/%3E%3Cpolygon%20points=%22509.3,64.83%20888.2,66.9%20909.68,73.64%20897.66,186.74%20875.52,192.65%20508.41,187.2%20488.18,180.84%20488.41,71.14%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22511.05,70.54%20885.79,72.74%20903.42,77.91%20892.43,182.65%20874.29,187.19%20510.2,181.93%20493.57,177.03%20493.92,75.35%22%20/%3E%3Cpath%20d=%22M524.9,169.63C524.93,167.44%20523.16,165.64%20520.95,165.62C518.74,165.59%20516.94,167.34%20516.92,169.52C516.9,171.71%20518.67,173.5%20520.87,173.53C523.07,173.56%20524.88,171.82%20524.9,169.63Z%22%20stroke-width=%221%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M525.88,83.84C525.9,81.55%20524.1,79.69%20521.84,79.67C519.59,79.66%20517.74,81.5%20517.72,83.78C517.7,86.06%20519.51,87.92%20521.76,87.94C524.01,87.95%20525.85,86.12%20525.88,83.84Z%22%20stroke-width=%221%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M868.66,174.27C868.88,172.03%20867.17,170.18%20864.85,170.15C862.52,170.12%20860.47,171.91%20860.25,174.16C860.03,176.39%20861.74,178.23%20864.06,178.27C866.38,178.3%20868.44,176.51%20868.66,174.27Z%22%20stroke-width=%221%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M877.34,86.26C877.57,83.92%20875.83,82%20873.45,81.99C871.07,81.97%20868.96,83.86%20868.74,86.2C868.51,88.54%20870.25,90.45%20872.62,90.47C875,90.49%20877.11,88.6%20877.34,86.26Z%22%20stroke-width=%221%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22556.78,388.87%20581.16,389.61%20581.61,372.95%20557.12,372.24%22%20/%3E%3Cpolygon%20points=%22557.12,372.24%20581.61,372.95%20579.23,308.31%20558.92,307.83%22%20/%3E%3Cpolygon%20points=%22558.3,353.97%20580.15,354.57%20581.87,241.77%20560.76,241.37%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22580.15,354.57%20578.66,311.68%20581.87,241.77%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22855.45,397.91%20805.7,328.08%20806.92,313.79%20857.17,380.94%22%20/%3E%3Cpolygon%20points=%22855.45,397.91%20880.96,398.68%20882.8,381.68%20857.17,380.94%22%20/%3E%3Cpolygon%20points=%22857.17,380.94%20882.8,381.68%20828.02,314.3%20806.92,313.79%22%20/%3E%3Cpolygon%20points=%22841.9,361.79%20864.71,362.42%20856.62,246.97%20834.61,246.56%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22864.71,362.42%20828.7,317.75%20856.62,246.97%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22537.83,386.39%20899.42,397.28%20901.33,380.33%20538.09,369.86%22%20/%3E%3Cpolygon%20points=%22538.09,369.86%20901.33,380.33%20892.79,370.45%20538.82,360.49%22%20/%3E%3Cpolygon%20points=%22554.46,210.73%20862.03,215.84%20884.69,366.04%20550.63,356.74%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22554.52,207.32%20862.37,212.35%20885.09,362.4%20550.69,353.19%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22554.58,204.22%20706.32,215.44%20862.68,209.18%20885.45,359.08%20715.4,363.62%20550.75,349.95%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22556.37,205.2%20706.37,216.26%20715.34,362.49%20552.74,349.05%22%20/%3E%3Cpolygon%20points=%22556.93,381.37%20569.5,381.74%20570.02,360.05%20557.37,359.7%22%20/%3E%3Cpolygon%20points=%22557.37,359.7%20570.02,360.05%20569.97,351.5%20557.61,351.17%22%20/%3E%3Cpolygon%20points=%22869.2,390.64%20862.04,381.22%20864.26,359.56%20871.51,368.5%22%20/%3E%3Cpolygon%20points=%22869.2,390.64%20882.38,391.03%20884.78,368.87%20871.51,368.5%22%20/%3E%3Cpolygon%20points=%22871.51,368.5%20884.78,368.87%20877.2,359.91%20864.26,359.56%22%20/%3E%3Cpolygon%20points=%22412.06,467.79%20656.25,476.76%20661.05,377.88%20410.25,370.56%22%20/%3E%3Cpolygon%20points=%22410.25,370.56%20661.05,377.88%20648.52,326.39%20431.01,320.88%22%20/%3E%3Cpolygon%20points=%22446.01,409.47%20622.91,415.16%20640.34,420.02%20638.46,463.32%20620.91,466.89%20446.48,460.6%20429.56,455.86%20428.97,413.17%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M442.59,436.34C442.57,434.4%20440.86,432.77%20438.77,432.7C436.69,432.62%20435.02,434.14%20435.04,436.08C435.06,438.02%20436.77,439.65%20438.85,439.72C440.93,439.79%20442.61,438.28%20442.59,436.34Z%22%20stroke-width=%220.85%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M633.36,442.86C633.44,440.9%20631.77,439.24%20629.62,439.17C627.47,439.1%20625.66,440.63%20625.59,442.6C625.51,444.56%20627.18,446.21%20629.33,446.28C631.47,446.36%20633.28,444.83%20633.36,442.86Z%22%20stroke-width=%220.85%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22723.84,465.56%20907.14,472.1%20928.1,400.97%20734.45,395.09%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22907.14,472.1%20928.1,400.97%20930.69,493.31%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22729.6,498.58%20937.34,506.51%20930.91,497.6%20726.83,489.95%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22744.39,395.39%20917.89,400.66%20928.23,405.71%20930.56,488.45%20920.36,492.93%20744.71,486.39%20734.64,481.24%20734.46,399.77%22%20stroke-width=%221.75%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M545.48,306.3%20544.82,315.53M545.48,306.3%20550.04,41.08M550.04,41.08%20549.48,42.57M544.82,315.53%20549.48,42.57M513.79,314.76%20544.82,315.53M516.21,42.45%20549.48,42.57M513.79,314.76%20516.21,42.45M517.79,40.97%20550.04,41.08M517.79,40.97%20516.21,42.45M552.93,305.76%20552.28,319.59M552.93,305.76%20553.15,294.46M553.15,294.46%20552.5,307.83M552.28,319.59%20552.5,307.83M505.46,318.42%20552.28,319.59M505.54,306.7%20552.5,307.83M505.46,318.42%20505.54,306.7M508.18,293.42%20553.15,294.46M508.18,293.42%20505.54,306.7M823.15,312.95%20830.87,322.58M823.15,312.95%20847.6,42.16M847.6,42.16%20856.67,43.72M830.87,322.58%20856.67,43.72M830.87,322.58%20863.43,323.39M863.43,323.39%20891.71,43.85M856.67,43.72%20891.71,43.85M881.51,42.28%20891.71,43.85M847.6,42.16%20881.51,42.28M814.84,312.02%20826.03,326.42M814.84,312.02%20815.85,300.51M815.85,300.51%20827.12,314.44M826.03,326.42%20827.12,314.44M826.03,326.42%20875.19,327.65M875.19,327.65%20876.45,315.62M827.12,314.44%20876.45,315.62M862.98,301.6%20876.45,315.62M815.85,300.51%20862.98,301.6M556.78,388.87%20581.16,389.61M581.16,389.61%20581.61,372.95M557.12,372.24%20581.61,372.95M556.78,388.87%20557.12,372.24M579.23,308.31%20581.61,372.95M558.92,307.83%20579.23,308.31M558.92,307.83%20557.12,372.24M805.7,328.08%20855.45,397.91M805.7,328.08%20806.92,313.79M806.92,313.79%20857.17,380.94M855.45,397.91%20857.17,380.94M855.45,397.91%20880.96,398.68M880.96,398.68%20882.8,381.68M857.17,380.94%20882.8,381.68M828.02,314.3%20882.8,381.68M806.92,313.79%20828.02,314.3M537.83,386.39%20899.42,397.28M899.42,397.28%20901.33,380.33M538.09,369.86%20901.33,380.33M537.83,386.39%20538.09,369.86M892.79,370.45%20901.33,380.33M538.82,360.49%20892.79,370.45M538.82,360.49%20538.09,369.86M556.93,381.37%20569.5,381.74M569.5,381.74%20570.02,360.05M557.37,359.7%20570.02,360.05M556.93,381.37%20557.37,359.7M569.97,351.5%20570.02,360.05M557.61,351.17%20569.97,351.5M557.61,351.17%20557.37,359.7M862.04,381.22%20869.2,390.64M862.04,381.22%20864.26,359.56M864.26,359.56%20871.51,368.5M869.2,390.64%20871.51,368.5M869.2,390.64%20882.38,391.03M882.38,391.03%20884.78,368.87M871.51,368.5%20884.78,368.87M877.2,359.91%20884.78,368.87M864.26,359.56%20877.2,359.91M412.06,467.79%20656.25,476.76M656.25,476.76%20661.05,377.88M410.25,370.56%20661.05,377.88M412.06,467.79%20410.25,370.56M648.52,326.39%20661.05,377.88M431.01,320.88%20648.52,326.39M431.01,320.88%20410.25,370.56%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.75%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M511.05,70.54%20885.79,72.74M445.98,412.01%20622.84,417.73%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.15%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M516.24,155.07%20547.63,155.46M833.62,151.57%20860.69,151.89M529.07,91.36%20547.91,91.5M821.45,96.1%20848.41,96.3%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.12%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M715.4,363.62%20706.32,215.44%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.62%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M706.67,333.28%20720.47,333.63M701.72,247.2%20714.87,247.46%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.55%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M410.77,398.52%20659.67,406.33%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.3%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M417.92,376.56%20652.89,383.53%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.1%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M746.51,400.59%20915.87,405.79%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.21%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3C/mask%3E%3Crect%20width=%22960%22%20height=%22540%22%20fill=%22white%22%20mask=%22url(%23desk)%22%20/%3E%3C/svg%3E"}},"portrait":{"width":600,"height":800,"controls":{"multiplayer":[[107.1,597.03],[437.58,590.21],[432.67,656.28],[114.07,663.7]],"story":[[369.23,226.95],[468.08,220.8],[475.22,309.02],[373.38,315.48]],"training":[[128.05,485.77],[283.21,483.24],[283.65,535.02],[132.62,537.79]],"leisure":[[340.92,447.14],[475.09,445.13],[476.06,500.59],[341.73,502.89]]},"avatar":{"x":134,"y":296.6,"ground":346,"width":104},"shadow":{"eyeHeight":1.16,"focalLength":825,"basis":[[0.9993908270190958,0,-0.03489949670250097],[0.013073581571653742,0.9271838545667874,0.37437839320073446],[0.032358249875065734,-0.374606593415912,0.9266190392142547]],"light":[0.46,0.37],"receiverMask":"data:image/svg+xml,%3Csvg%20xmlns=%22http://www.w3.org/2000/svg%22%20viewBox=%220%200%20600%20800%22%20preserveAspectRatio=%22none%22%3E%3Cmask%20id=%22desk%22%20maskUnits=%22userSpaceOnUse%22%20mask-type=%22luminance%22%20x=%220%22%20y=%220%22%20width=%22600%22%20height=%22800%22%3E%3Cpolygon%20points=%2257.18,298.19%20486.74,294.32%20734.78,553.55%20-192.89,571.58%22%20fill=%22white%22%20/%3E%3Cpolygon%20points=%2279.8,579.09%20463.62,571.44%20484.55,576.38%20475.67,666.15%20454.87,671.47%2091.74,680.15%2070.17,675.76%2058.35,584.97%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%2282.04,584.09%20461.58,576.45%20478.77,580.2%20470.78,663.37%20453.7,667.5%2092.83,676.06%2075.12,672.7%2064.43,588.61%22%20/%3E%3Cpath%20d=%22M106.71,665.82C106.51,664.04%20104.56,662.65%20102.35,662.7C100.13,662.75%2098.5,664.23%2098.7,666C98.9,667.77%20100.85,669.16%20103.06,669.11C105.27,669.06%20106.9,667.59%20106.71,665.82Z%22%20stroke-width=%221%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M99.01,595.1C98.8,593.18%2096.76,591.66%2094.46,591.71C92.16,591.76%2090.46,593.35%2090.68,595.27C90.9,597.18%2092.93,598.69%2095.23,598.64C97.53,598.6%2099.22,597.01%2099.01,595.1Z%22%20stroke-width=%221%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M447.71,657.86C447.85,656.1%20446.22,654.72%20444.07,654.77C441.91,654.82%20440.05,656.28%20439.91,658.04C439.77,659.79%20441.4,661.17%20443.55,661.12C445.7,661.07%20447.56,659.61%20447.71,657.86Z%22%20stroke-width=%221%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M453.51,587.8C453.66,585.91%20451.98,584.4%20449.73,584.45C447.49,584.49%20445.55,586.07%20445.41,587.97C445.26,589.86%20446.95,591.36%20449.18,591.31C451.41,591.27%20453.35,589.7%20453.51,587.8Z%22%20stroke-width=%221%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22268.6,351.36%20268.64,312.8%20268.5,303.05%20268.43,340.28%22%20/%3E%3Cpolygon%20points=%22252.65,351.54%20268.6,351.36%20268.43,340.28%20252.4,340.46%22%20/%3E%3Cpolygon%20points=%22252.4,340.46%20268.43,340.28%20268.5,303.05%20254.65,303.18%22%20/%3E%3Cpolygon%20points=%22253.57,330.05%20268.03,329.91%20266.81,234.97%20252.4,235.06%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22268.03,329.91%20268.12,305.27%20266.81,234.97%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22463.59,349.18%20437.4,311.17%20438.02,301.48%20464.45,338.18%22%20/%3E%3Cpolygon%20points=%22463.59,349.18%20479.27,349.01%20480.22,338.01%20464.45,338.18%22%20/%3E%3Cpolygon%20points=%22464.45,338.18%20480.22,338.01%20451.67,301.36%20438.02,301.48%22%20/%3E%3Cpolygon%20points=%22456.53,327.96%20470.76,327.81%20468.73,233.64%20454.55,233.73%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22470.76,327.81%20452.01,303.55%20468.73,233.64%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22240.22,350.59%20490.74,347.8%20491.74,336.85%20239.9,339.54%22%20/%3E%3Cpolygon%20points=%22239.9,339.54%20491.74,336.85%20487.36,331.54%20240.48,334.13%22%20/%3E%3Cpolygon%20points=%22247.42,214.02%20472.36,212.72%20481.93,328.52%20248,330.94%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22247.36,211.6%20472.54,210.32%20482.13,326.15%20247.94,328.56%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22247.31,209.39%20360.34,214.9%20472.71,208.13%20482.32,324%20365.46,331.24%20247.89,326.38%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22248.68,210.17%20360.37,215.57%20365.42,330.39%20249.31,325.62%22%20/%3E%3Cpolygon%20points=%22260.74,346.39%20260.89,341.24%20260.63,327.03%20260.47,331.94%22%20/%3E%3Cpolygon%20points=%22252.51,346.48%20260.74,346.39%20260.47,331.94%20252.18,332.03%22%20/%3E%3Cpolygon%20points=%22252.18,332.03%20260.47,331.94%20260.63,327.03%20252.49,327.11%22%20/%3E%3Cpolygon%20points=%22471.91,344.07%20468.21,339.01%20469.33,324.9%20473.08,329.73%22%20/%3E%3Cpolygon%20points=%22471.91,344.07%20480,343.99%20481.23,329.65%20473.08,329.73%22%20/%3E%3Cpolygon%20points=%22473.08,329.73%20481.23,329.65%20477.34,324.82%20469.33,324.9%22%20/%3E%3Cpolygon%20points=%22102.82,547.33%20314.24,543.37%20314.99,442.9%2092.3,446.19%22%20/%3E%3Cpolygon%20points=%2292.3,446.19%20314.99,442.9%20308.55,390.31%20117.17,392.74%22%20/%3E%3Cpolygon%20points=%22128.56,484.15%20282.77,481.64%20297.8,486.03%20297.85,532.08%20283.25,536.75%20133.41,539.51%20118.2,535.36%20113.78,489.06%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M128.59,513.55C128.44,511.85%20126.73,510.49%20124.76,510.52C122.8,510.55%20121.33,511.97%20121.49,513.68C121.65,515.38%20123.37,516.73%20125.32,516.7C127.28,516.67%20128.75,515.26%20128.59,513.55Z%22%20stroke-width=%220.85%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M292.4,510.7C292.39,509%20290.81,507.65%20288.88,507.68C286.94,507.71%20285.37,509.12%20285.39,510.82C285.4,512.52%20286.98,513.86%20288.91,513.83C290.84,513.8%20292.41,512.4%20292.4,510.7Z%22%20stroke-width=%220.85%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22330.14,493.23%20470.26,490.88%20482.51,435.92%20333.13,438.1%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22470.26,490.88%20482.51,435.92%20483.82,509.95%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22330.09,523.06%20488.72,520.22%20485.03,512.59%20329.06,515.34%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpolygon%20points=%22340.94,437.99%20474.79,436.04%20482.58,439.77%20483.75,506.09%20476.08,510.08%20342.02,512.43%20334.14,508.69%20333.18,441.97%22%20stroke-width=%221.6%22%20stroke-linejoin=%22round%22%20stroke=%22black%22%20/%3E%3Cpath%20d=%22M82.04,584.09%20461.58,576.45M128.69,486.45%20282.79,483.93%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.15%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M96.4,654.29%20128.84,653.55M413.47,641.16%20439.53,640.57M103.26,601.31%20122.95,600.9M399.55,597.2%20425.86,596.65%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.12%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M268.64,312.8%20268.6,351.36M268.64,312.8%20268.5,303.05M268.5,303.05%20268.43,340.28M268.6,351.36%20268.43,340.28M252.65,351.54%20268.6,351.36M252.4,340.46%20268.43,340.28M252.65,351.54%20252.4,340.46M254.65,303.18%20268.5,303.05M254.65,303.18%20252.4,340.46M437.4,311.17%20463.59,349.18M437.4,311.17%20438.02,301.48M438.02,301.48%20464.45,338.18M463.59,349.18%20464.45,338.18M463.59,349.18%20479.27,349.01M479.27,349.01%20480.22,338.01M464.45,338.18%20480.22,338.01M451.67,301.36%20480.22,338.01M438.02,301.48%20451.67,301.36M240.22,350.59%20490.74,347.8M490.74,347.8%20491.74,336.85M239.9,339.54%20491.74,336.85M240.22,350.59%20239.9,339.54M487.36,331.54%20491.74,336.85M240.48,334.13%20487.36,331.54M240.48,334.13%20239.9,339.54M260.89,341.24%20260.74,346.39M260.89,341.24%20260.63,327.03M260.63,327.03%20260.47,331.94M260.74,346.39%20260.47,331.94M252.51,346.48%20260.74,346.39M252.18,332.03%20260.47,331.94M252.51,346.48%20252.18,332.03M252.49,327.11%20260.63,327.03M252.49,327.11%20252.18,332.03M468.21,339.01%20471.91,344.07M468.21,339.01%20469.33,324.9M469.33,324.9%20473.08,329.73M471.91,344.07%20473.08,329.73M471.91,344.07%20480,343.99M480,343.99%20481.23,329.65M473.08,329.73%20481.23,329.65M477.34,324.82%20481.23,329.65M469.33,324.9%20477.34,324.82M102.82,547.33%20314.24,543.37M314.24,543.37%20314.99,442.9M92.3,446.19%20314.99,442.9M102.82,547.33%2092.3,446.19M308.55,390.31%20314.99,442.9M117.17,392.74%20308.55,390.31M117.17,392.74%2092.3,446.19%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.6%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M365.46,331.24%20360.34,214.9%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.62%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M359.58,308.4%20369.33,308.31M356.72,240.82%20366.25,240.76%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.55%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M95.38,475.78%20314.77,472.29%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.3%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M100.09,451.38%20307.76,448.27%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.1%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3Cpath%20d=%22M342.65,442.2%20473.22,440.27%22%20fill=%22none%22%20stroke=%22black%22%20stroke-width=%221.21%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%20/%3E%3C/mask%3E%3Crect%20width=%22600%22%20height=%22800%22%20fill=%22white%22%20mask=%22url(%23desk)%22%20/%3E%3C/svg%3E"}}};
    // END generated scene geometry

    const root = document.documentElement;
    const view = document.getElementById('view-login');
    const scene = document.getElementById('garden-entry-scene');
    if (!view || !scene) return;
    const mobilePointer = window.matchMedia('(pointer: coarse)');
    const initialScale = Number(document.querySelector('meta[name="viewport"]')?.content.match(/initial-scale=([\d.]+)/)?.[1]) || 1;
    const stageScaleProperty = '--entry-stage-scale';
    let stageScale = 1;

    function syncStageScale() {
        // Keep the stage in the phone's original viewport units even when browser zoom changes the layout viewport.
        // Pinch zoom only changes the visual viewport and stays independent of the scene layout.
        const scale = !root.dataset.uiViewport && mobilePointer.matches && CSS.supports('zoom', '1') && window.screen.width > 0
            ? window.innerWidth * initialScale / window.screen.width : 1;
        stageScale = Math.abs(scale - 1) < .005 || scale <= 0 ? 1 : scale;
        const value = String(stageScale);
        if (root.style.getPropertyValue(stageScaleProperty) !== value) {
            root.style.setProperty(stageScaleProperty, value);
            return true;
        }
        return false;
    }

    const container = view.querySelector('.login-container');
    const app = view.closest('#app');
    const profile = document.getElementById('home-identity-widget');
    const avatarButton = document.getElementById('home-id-avatar');
    if (!profile || !avatarButton) return;
    const profileParts = Array.from(profile.querySelectorAll('.home-id-card, .home-id-avatar, .home-id-name'));
    const shadowReceiver = document.getElementById('garden-tabletop-shadows');
    const shadowPlane = document.getElementById('garden-tabletop-shadow-plane');
    const avatarShadow = document.getElementById('garden-avatar-shadow');
    const cardShadows = Array.from(profile.querySelectorAll('.home-id-card'), (button) => ({
        button, shape: document.getElementById(`${button.id}-shadow`),
    }));
    const controlKey = {
        'garden-entry-multiplayer': 'multiplayer',
        'story-mode-entry-row': 'story',
        'solo-training-entry-row': 'training',
        'minigame-2048-entry-row': 'leisure',
    };
    const controls = Array.from(scene.children).map((row) => ({
        row, button: row.querySelector('button'), key: controlKey[row.id],
    })).filter(({ button, key }) => button && key);
    const toolbar = root.querySelector('#app > .top-action-buttons');
    const pass = document.getElementById('btn-pass-top');
    const title = view.querySelector('.title-main');
    let wallet;
    const obstacles = Array.from(view.querySelectorAll(
        '.title-main, .title-sub, .beta-mode-badge, ' +
        '#account-warning-banner, #login-error, #garden-entry-tools button, #garden-entry-tools a, .home-copyright, .home-icp',
    ));
    if (toolbar) obstacles.push(...toolbar.querySelectorAll('.top-icon-btn'));
    const status = document.querySelector('#app > .status-bar');
    if (status) obstacles.push(status);
    const context = document.createElement('canvas').getContext('2d');
    const textPainter = window.GTNExperimentalEntryText;
    const highContrast = window.matchMedia('(forced-colors: active)');
    const maxFont = { multiplayer: 76, story: 45, training: 42, leisure: 38 };
    const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
    const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
    const pixels = (value) => `${Math.round(value * 100) / 100}px`;
    let fontRevision = 0;

    function bounds(points) {
        return {
            left: Math.min(...points.map((point) => point[0])),
            right: Math.max(...points.map((point) => point[0])),
            top: Math.min(...points.map((point) => point[1])),
            bottom: Math.max(...points.map((point) => point[1])),
        };
    }

    function fits(a, b) {
        const rounding = .1;
        return a.left >= b.left - rounding && a.right <= b.right + rounding &&
            a.top >= b.top - rounding && a.bottom <= b.bottom + rounding;
    }

    function overlaps(a, b, gap = 3) {
        return a.left < b.right + gap && a.right > b.left - gap &&
            a.top < b.bottom + gap && a.bottom > b.top - gap;
    }

    function cropOffsets(canvas, image, min, max, leading, trailing, alignment) {
        const overflow = Math.max(0, image - canvas);
        const preferred = -overflow * alignment;
        const earliest = Math.max(-overflow, leading - min);
        const latest = Math.min(0, canvas - trailing - max);
        if (earliest > latest) return [...new Set([preferred, -overflow, 0])];
        return [...new Set([clamp(preferred, earliest, latest), earliest, latest, (earliest + latest) / 2])];
    }

    function artScales(cover, minimum, contentSize, artSpan, preferFramed = false) {
        const framed = clamp((contentSize - 14) / artSpan, minimum, (cover + minimum) / 2);
        return [...new Set(preferFramed ? [framed, cover, minimum] : [cover, framed, minimum])];
    }

    function projectivePlane(points) {
        // Unit rectangle-to-quad homography, relative to the projected top-left corner.
        const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = points;
        const dx1 = x1 - x2;
        const dx2 = x3 - x2;
        const dx3 = x0 - x1 + x2 - x3;
        const dy1 = y1 - y2;
        const dy2 = y3 - y2;
        const dy3 = y0 - y1 + y2 - y3;
        const determinant = dx1 * dy2 - dx2 * dy1;
        if (Math.abs(determinant) < 0.01) return null;
        const g = (dx3 * dy2 - dx2 * dy3) / determinant;
        const h = (dx1 * dy3 - dx3 * dy1) / determinant;
        const a = (1 + g) * (x1 - x0);
        const b = (1 + h) * (x3 - x0);
        const d = (1 + g) * (y1 - y0);
        const e = (1 + h) * (y3 - y0);
        return {
            point(u, v) {
                const divisor = 1 + g * u + h * v;
                return [x0 + (a * u + b * v) / divisor, y0 + (d * u + e * v) / divisor];
            },
            transform(width, height) {
                const matrix = [
                    a / width, d / width, 0, g / width,
                    b / height, e / height, 0, h / height,
                    0, 0, 1, 0, 0, 0, 0, 1,
                ];
                return `matrix3d(${matrix.map((value) => Math.round(value * 1e7) / 1e7).join(',')})`;
            },
        };
    }

    function projectTabletop(art, placement, contact, width, height) {
        const { eyeHeight, focalLength, basis, light } = art.shadow;
        const [right, up, forward] = basis;
        const sx = placement.imageWidth / art.width;
        const sy = placement.imageHeight / art.height;
        function ray(x, y) {
            const u = ((x - placement.x) / sx - art.width / 2) / focalLength;
            const v = (art.height / 2 - (y - placement.y) / sy) / focalLength;
            return forward.map((value, i) => value + u * right[i] + v * up[i]);
        }
        const [, contactY, contactZ] = ray(...contact);
        if (contactY >= 0 || contactZ <= 0) return null;
        // Fix one world depth for the entire profile using the avatar's visible footprint.
        const planeDepth = -eyeHeight * contactZ / contactY;
        const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
        const corners = [[0, 0], [width, 0], [width, height], [0, height]].map(([x, y]) => {
            const [dx, dy, dz] = ray(x, y);
            const distance = planeDepth / dz;
            const altitude = eyeHeight + distance * dy;
            const projected = [distance * dx + light[0] * altitude, -eyeHeight, planeDepth + light[1] * altitude];
            const scale = focalLength / dot(projected, forward);
            return [
                placement.x + (art.width / 2 + scale * dot(projected, right)) * sx,
                placement.y + (art.height / 2 - scale * dot(projected, up)) * sy,
            ];
        });
        if (!corners.every((corner) => corner.every(Number.isFinite))) return null;
        const plane = projectivePlane(corners);
        return plane && `translate(${pixels(corners[0][0])}, ${pixels(corners[0][1])}) ${plane.transform(width, height)}`;
    }

    let updateShadowContact;
    function layoutTabletopShadows(art, placement, localBounds, width, height) {
        if (!shadowReceiver || !shadowPlane || !avatarShadow) return;
        const avatar = localBounds(avatarButton.getBoundingClientRect());
        const avatarWidth = avatar.right - avatar.left;
        const avatarHeight = avatar.bottom - avatar.top;
        if (!(avatarWidth > 0 && avatarHeight > 0)) {
            shadowReceiver.hidden = true;
            updateShadowContact = null;
            return;
        }
        function place(shape, left, top, w, h) {
            Object.assign(shape.style, { left: pixels(left), top: pixels(top), width: pixels(w), height: pixels(h) });
        }
        place(avatarShadow, avatar.left, avatar.top, avatarWidth, avatarHeight);
        for (const { button, shape } of cardShadows) {
            if (!shape) continue;
            const bounds = localBounds(button.getBoundingClientRect());
            const style = getComputedStyle(button);
            const w = parseFloat(style.width);
            const h = parseFloat(style.height);
            place(shape, (bounds.left + bounds.right - w) / 2, (bounds.top + bounds.bottom - h) / 2, w, h);
            shape.style.transform = style.transform;
        }
        shadowReceiver.style.setProperty('--entry-shadow-mask', `url("${art.shadow.receiverMask}")`);
        updateShadowContact = () => {
            const x = parseFloat(avatarShadow.style.getPropertyValue('--skin-shadow-contact-x')) || 0;
            const y = parseFloat(avatarShadow.style.getPropertyValue('--skin-shadow-contact'));
            const contact = [
                (avatar.left + avatar.right) / 2 + x * avatarWidth,
                (avatar.top + avatar.bottom) / 2 + (Number.isFinite(y) ? y : .5) * avatarHeight,
            ];
            const transform = projectTabletop(art, placement, contact, width, height);
            shadowReceiver.hidden = !transform;
            if (transform) shadowPlane.style.transform = transform;
        };
        updateShadowContact();
    }

    function measureLabel(control) {
        const text = control.button.textContent.trim().replace(/\s+/gu, ' ');
        const style = getComputedStyle(control.button);
        context.font = `700 32px ${style.fontFamily}`;
        const textWidth = Math.max(1, context.measureText(text).width);
        const words = text.split(/\s+/u);
        const pieces = words.length === 1 && /[\u3000-\u9fff]/u.test(text) ? Array.from(text) : words;
        const joiner = words.length === 1 ? '' : ' ';
        let twoLineWidth = textWidth;
        let twoLines = [text];
        for (let i = 1; i < pieces.length; i += 1) {
            const lines = [pieces.slice(0, i).join(joiner), pieces.slice(i).join(joiner)];
            const lineWidth = Math.max(...lines.map((line) => context.measureText(line).width));
            if (lineWidth < twoLineWidth) {
                twoLineWidth = lineWidth;
                twoLines = lines;
            }
        }
        return {
            ...control, text, textWidth, twoLines, twoLineWidth, hasWordBreaks: words.length > 1,
            fontFamily: style.fontFamily, fill: style.color, loading: control.button.classList.contains('is-loading'),
        };
    }

    function captionLayout(control, width, height, limit) {
        const spinnerWidth = control.loading ? 22 : 0;
        const available = Math.max(1, (width - spinnerWidth) * .85);
        const singleLine = Math.min(limit, height * .69, 32 * available / control.textWidth);
        const twoLine = Math.min(limit, height * .42, 32 * available / control.twoLineWidth);
        const wrap = twoLine >= singleLine + 3 && (control.hasWordBreaks || singleLine < 22);
        const font = Math.floor(Math.max(1, wrap ? twoLine : singleLine));
        return {
            wrap, font, spinnerWidth,
            lines: wrap ? control.twoLines : [control.text],
            inkWidth: font * (wrap ? control.twoLineWidth : control.textWidth) / 32,
        };
    }

    function measureFace(control, points, targetSize) {
        const [tl, tr, br, bl] = points;
        const top = distance(tl, tr);
        const bottom = distance(bl, br);
        const left = distance(tl, bl);
        const right = distance(tr, br);
        const width = (top + bottom) / 2;
        const height = (left + right) / 2;
        // Measure the perpendicular height as well as the slanted side length.
        const perpendicular = (a, b, c) => Math.abs(
            (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]),
        ) / distance(a, b);
        const hitHeight = Math.min(perpendicular(tl, tr, bl), perpendicular(bl, br, tr));
        if (Math.min(top, bottom, hitHeight) < targetSize) return null;
        const plane = projectivePlane(points);
        if (!plane) return null;

        const caption = captionLayout(control, width, hitHeight, maxFont[control.key]);
        const readability = caption.font * Math.min(top, bottom) / width;
        if (readability < 15) return null;
        return { row: control.row, bounds: bounds(points), width, height, caption, transform: plane.transform(width, height), origin: tl };
    }

    function paintCaption(control, face, compact, stageWidth, stageHeight) {
        const { button, row } = control;
        if (!textPainter || highContrast.matches || !control.text) {
            button.removeAttribute('data-entry-caption-painted');
            return;
        }
        const width = face?.width ?? button.offsetWidth;
        const height = face?.height ?? button.offsetHeight;
        const viewportWidth = window.GtnExperimentalUi?.layoutViewport()?.width || window.innerWidth;
        const fallbackSize = compact && stageHeight <= 380
            ? clamp(stageWidth * .033, 17, 21)
            : clamp(viewportWidth / stageScale * .0245, 21, 32);
        const { font, lines, spinnerWidth, inkWidth } = face?.caption
            ?? captionLayout(control, width, height, fallbackSize);
        const { fontFamily, fill } = control;
        const canvas = row.querySelector('.garden-mode-caption') || document.createElement('canvas');
        if (!canvas.parentNode) {
            canvas.className = 'garden-painted-layer garden-mode-caption';
            canvas.setAttribute('aria-hidden', 'true');
            row.appendChild(canvas);
        }
        const key = JSON.stringify([font, fontFamily, fill, lines, spinnerWidth, fontRevision]);
        const drawn = textPainter.paint(canvas, width, height, key, (ctx) => {
            ctx.font = `700 ${font}px ${fontFamily}`;
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillStyle = fill;
            if (control.key === 'multiplayer') {
                ctx.shadowColor = '#452617';
                ctx.shadowOffsetY = 2;
            }
            lines.forEach((line, i) => {
                const dy = (i - (lines.length - 1) / 2) * font * 1.08;
                ctx.fillText(line, (width + spinnerWidth) / 2, height / 2 + dy);
            });
        });
        button.toggleAttribute('data-entry-caption-painted', drawn);
        if (drawn && control.loading) {
            row.style.setProperty('--entry-caption-spinner-left', pixels((width - inkWidth - spinnerWidth) / 2));
        }
    }

    function visibleFace(control, x, y, viewBounds, blocked, targetSize) {
        const points = control.points.map(([px, py]) => [px + x, py + y]);
        const plane = projectivePlane(points);
        if (!plane) return null;
        // First try the full face. A shallow inset leaves the label on its plane
        // when decoration or a neighboring tool is near the edge of the plaque.
        for (const [left, top, right, bottom] of [
            [0, 0, 1, 1],
            [.06, 0, .94, 1],
            [.05, 0, .95, .85],
            [.05, .08, .95, 1],
        ]) {
            const corners = [
                plane.point(left, top), plane.point(right, top),
                plane.point(right, bottom), plane.point(left, bottom),
            ];
            const footprint = bounds(corners);
            if (!fits(footprint, viewBounds) || blocked.some((block) => overlaps(footprint, block))) continue;
            const face = measureFace(control, corners, targetSize);
            if (face) return face;
        }
        return null;
    }

    function reserveFallbackSpace(faces, count, width, bottom, blocked) {
        // The mixed layout uses a single narrow column at the left of the scene.
        while (faces.length && faces.length < count) {
            const unplaced = count - faces.length;
            const dock = {
                left: 12,
                right: 18 + Math.min(width * .34, 240),
                top: bottom - unplaced * 82,
                bottom: bottom - 10,
            };
            if (blocked.some((block) => overlaps(block, dock))) return [];
            const clear = faces.filter((face) => !overlaps(face.bounds, dock));
            if (clear.length === faces.length) break;
            faces = clear;
        }
        return faces;
    }

    let frame = 0;
    function update() {
        frame = 0;
        if (root.dataset.uiShell !== 'experimental' || view.classList.contains('hidden')) return;
        if (syncStageScale()) schedule();
        const stageWidth = app?.clientWidth ?? view.clientWidth;
        const stageHeight = app?.clientHeight ?? view.clientHeight;
        const compactFlow = stageHeight <= 290 || (stageWidth <= 360 && stageHeight <= 500);
        if (!compactFlow && view.hasAttribute('data-entry-flow')) view.scrollTop = 0;
        view.toggleAttribute('data-entry-flow', compactFlow);
        if (compactFlow) {
            view.dataset.entryScene = stageWidth <= stageHeight ? 'portrait' : 'wide';
            view.removeAttribute('data-entry-compact');
            view.removeAttribute('data-entry-tight');
            scene.dataset.entryLayout = 'shelf';
            for (const control of controls) {
                const { row, button } = control;
                row.removeAttribute('data-entry-face');
                if (context && button.getClientRects().length) {
                    paintCaption(measureLabel(control), null, true, stageWidth, stageHeight);
                }
            }
            textPainter?.sync();
            return;
        }
        const width = scene.clientWidth;
        const height = scene.clientHeight;
        if (!width || !height || !context) return;
        const portrait = width <= height;
        const composition = portrait ? 'portrait' : 'wide';
        const compact = !portrait && (height <= 650 || width / height >= 2.2);
        const tight = compact && height <= 380;
        const art = geometry[composition];
        const { width: artWidth, height: artHeight, controls: props, avatar } = art;
        const fillX = width / artWidth;
        const fillY = height / artHeight;
        const cover = Math.max(fillX, fillY);
        if (view.dataset.entryScene !== composition) view.dataset.entryScene = composition;
        view.toggleAttribute('data-entry-compact', compact);
        view.toggleAttribute('data-entry-tight', tight);
        const profileSize = Math.min(avatar.width * cover * (compact ? .88 : 1.09), width * .37);
        container.style.setProperty('--entry-profile-size', pixels(profileSize));
        const clip = scene.getBoundingClientRect();
        if (!clip.width || !clip.height) return;
        const localBounds = (r) => ({
            left: (r.left - clip.left) * width / clip.width,
            right: (r.right - clip.left) * width / clip.width,
            top: (r.top - clip.top) * height / clip.height,
            bottom: (r.bottom - clip.top) * height / clip.height,
        });
        if (!wallet) {
            wallet = document.getElementById('dew-hud');
            if (wallet) sizes?.observe(wallet);
        }
        const walletBounds = wallet?.getClientRects().length ? localBounds(wallet.getBoundingClientRect()) : null;
        if (toolbar) {
            const walletSpace = portrait && walletBounds ? clamp(width - walletBounds.left + 4, 0, width * .37) : 0;
            toolbar.style.setProperty('--entry-wallet-space', pixels(walletSpace));
        }
        const toolbarClip = toolbar?.getClientRects().length ? toolbar.getBoundingClientRect() : null;
        const toolbarBottom = toolbarClip ? localBounds(toolbarClip).bottom + 36 : 0;
        container.style.setProperty('--entry-toolbar-title-top', pixels(toolbarBottom));
        const passBounds = pass?.getClientRects().length ? localBounds(pass.getBoundingClientRect()) : null;
        let titleLane = width;
        if (passBounds && title && passBounds.bottom + 12 > localBounds(title.getBoundingClientRect()).top) {
            const leftPadding = Number.parseFloat(getComputedStyle(container).paddingLeft) || 0;
            titleLane = passBounds.left - leftPadding - 14;
            if (titleLane < 140) {
                titleLane = width;
                container.style.setProperty('--entry-toolbar-title-top', pixels(Math.max(toolbarBottom, passBounds.bottom + 34)));
            }
        }
        container.style.setProperty('--entry-title-lane', pixels(titleLane));
        textPainter?.sync();
        const fixedObstacles = obstacles.flatMap((element) => {
            if (!element.getClientRects().length || getComputedStyle(element).visibility !== 'visible') return [];
            if (toolbarClip && element.parentElement === toolbar && element !== pass) {
                const { left, right, top, bottom } = element.getBoundingClientRect();
                const visibleLeft = Math.max(left, toolbarClip.left);
                const visibleRight = Math.min(right, toolbarClip.right);
                return visibleRight > visibleLeft
                    ? [localBounds({ left: visibleLeft, right: visibleRight, top, bottom })]
                    : [];
            }
            const painted = textPainter?.bounds(element);
            if (painted) return [localBounds(painted)];
            if (!element.matches('.title-main, .title-sub')) return [localBounds(element.getBoundingClientRect())];
            const text = document.createRange();
            text.selectNodeContents(element);
            return Array.from(text.getClientRects(), localBounds);
        });
        if (walletBounds) fixedObstacles.push(walletBounds);
        const statusTop = status?.getClientRects().length
            ? localBounds(status.getBoundingClientRect()).top - 4
            : height;
        const style = getComputedStyle(scene);
        const safe = (edge, minimum) => Math.max(
            minimum, Number.parseFloat(style.getPropertyValue(`--entry-safe-${edge}`)) || 0,
        );
        const viewBounds = {
            left: safe('left', 8), top: safe('top', 6), right: width - safe('right', 8),
            bottom: Math.min(height - safe('bottom', 6), statusTop),
        };
        container.style.setProperty('--entry-shelf-bottom', pixels(height - viewBounds.bottom + 8));
        const active = controls.filter(({ button }) => button.getClientRects().length)
            .map(measureLabel);
        if (!active.length) return;
        const profileBounds = localBounds(profile.getBoundingClientRect());
        const profileWidth = profileBounds.right - profileBounds.left;
        const profileHeight = profileBounds.bottom - profileBounds.top;
        const avatarBounds = localBounds(avatarButton.getBoundingClientRect());
        const avatarHeight = avatarBounds.bottom - avatarBounds.top;
        const profileObstacles = profileParts.filter((element) => element.getClientRects().length)
            .map((element) => localBounds(element.getBoundingClientRect()));
        const extent = bounds(active.flatMap(({ key }) => props[key]));
        const alignmentX = Number(style.getPropertyValue('--scene-align-x'));
        const alignmentY = Number(style.getPropertyValue('--scene-align-y'));
        const targetSize = clamp(Math.min(width, height) * .08, 34, 44);
        const preferFramed = portrait && cover > fillX * 1.55;
        const scales = fillX < fillY
            ? artScales(cover, fillX, viewBounds.right - viewBounds.left, extent.right - extent.left, preferFramed).map((sx) => [sx, cover])
            : artScales(cover, fillY, viewBounds.bottom - viewBounds.top, extent.bottom - extent.top).map((sy) => [cover, sy]);
        const profileBottom = viewBounds.bottom - (tight ? 6 : 0);
        const dockRight = 18 + Math.min(width * .34, 240);
        let placement;
        // On tall screens leave more of the table in frame. The buttons always follow the art scale.
        search: for (const [sx, sy] of scales) {
            const imageWidth = sx * artWidth;
            const imageHeight = sy * artHeight;
            const cropX = cropOffsets(width, imageWidth, extent.left * sx, extent.right * sx,
                viewBounds.left, width - viewBounds.right, alignmentX);
            const cropY = cropOffsets(height, imageHeight, extent.top * sy, extent.bottom * sy,
                viewBounds.top, height - viewBounds.bottom, alignmentY);
            const projected = active.map((control) => ({
                ...control, points: props[control.key].map(([x, y]) => [x * sx, y * sy]),
            }));
            for (const x of cropX) {
                for (const y of cropY) {
                    const inset = profileWidth / 2 + (compact ? 4 : 10);
                    const leftEdge = Math.min(width / 2, viewBounds.left + inset);
                    const rightEdge = Math.max(width / 2, viewBounds.right - inset);
                    const avatarX = compact ? avatar.x - avatar.width * .17 : avatar.x;
                    const profileX = clamp(x + avatarX * sx, leftEdge, rightEdge);
                    const profileTop = clamp(y + avatar.ground * sy - avatarHeight,
                        viewBounds.top, Math.max(viewBounds.top, profileBottom - profileHeight));
                    const dx = profileX - profileWidth / 2 - profileBounds.left;
                    const dy = profileTop - profileBounds.top;
                    const blocked = fixedObstacles.concat(profileObstacles.map((rect) => ({
                        left: rect.left + dx, right: rect.right + dx, top: rect.top + dy, bottom: rect.bottom + dy,
                    })));
                    const bottom = Math.min(height - 76, ...blocked
                        .filter((rect) => rect.top > height * .58 && rect.left < dockRight)
                        .map((rect) => rect.top));
                    const faces = [];
                    if (!highContrast.matches) {
                        for (const control of projected) {
                            const face = visibleFace(control, x, y, viewBounds, blocked, targetSize);
                            if (face && !faces.some((placed) => overlaps(face.bounds, placed.bounds, 0))) faces.push(face);
                        }
                    }
                    const clear = reserveFallbackSpace(faces, active.length, width, bottom, blocked);
                    if (!placement || clear.length > placement.faces.length) {
                        placement = { x, y, imageWidth, imageHeight, profileX, profileTop, bottom, faces: clear };
                    }
                    if (highContrast.matches || clear.length === active.length) break search;
                }
            }
        }

        const { x, y, imageWidth, imageHeight, profileX, profileTop, bottom, faces } = placement;
        container.style.setProperty('--entry-picture-width', pixels(imageWidth));
        container.style.setProperty('--entry-picture-height', pixels(imageHeight));
        container.style.setProperty('--entry-crop-x', pixels(x));
        container.style.setProperty('--entry-crop-y', pixels(y));
        container.style.setProperty('--entry-controls-bottom', pixels(height - bottom + 10));

        const leftShift = Math.min(clamp(avatar.width * imageWidth / artWidth * .12, 6, 18),
            Math.max(0, profileX - profileWidth / 2 - safe('left', 4)));
        container.style.setProperty('--entry-profile-left', pixels(profileX - leftShift));
        container.style.setProperty('--entry-profile-top', pixels(profileTop));
        layoutTabletopShadows(art, placement, localBounds, width, height);

        const mounted = new Map(faces.map((face) => [face.row, face]));
        for (const { row } of controls) row.toggleAttribute('data-entry-face', mounted.has(row));
        for (const face of faces) {
            face.row.toggleAttribute('data-entry-face-wrap', face.caption.wrap);
            face.row.style.setProperty('--entry-label-x', pixels(face.origin[0]));
            face.row.style.setProperty('--entry-label-y', pixels(face.origin[1]));
            face.row.style.setProperty('--entry-label-width', pixels(face.width));
            face.row.style.setProperty('--entry-label-height', pixels(face.height));
            face.row.style.setProperty('--entry-label-font', pixels(face.caption.font));
            face.row.style.setProperty('--entry-label-transform', face.transform);
        }
        scene.dataset.entryLayout = faces.length === active.length ? 'projected' : faces.length ? 'mixed' : 'shelf';
        for (const control of active) paintCaption(control, mounted.get(control.row), compact, width, height);
    }

    function schedule() {
        if (!frame) frame = window.requestAnimationFrame(update);
    }

    window.addEventListener('resize', schedule);
    window.addEventListener('focus', schedule);
    window.addEventListener('pageshow', schedule);
    document.addEventListener('visibilitychange', schedule);
    mobilePointer.addEventListener?.('change', schedule);
    window.screen.orientation?.addEventListener?.('change', schedule);
    avatarButton.addEventListener('gtn-tabletop-contact', () => updateShadowContact?.());
    highContrast.addEventListener?.('change', schedule);
    const sizes = window.ResizeObserver ? new ResizeObserver(schedule) : null;
    if (sizes) {
        if (app) sizes.observe(app);
        sizes.observe(scene);
        sizes.observe(profile);
        if (toolbar) sizes.observe(toolbar);
        obstacles.forEach((element) => sizes.observe(element));
        controls.forEach(({ button }) => sizes.observe(button));
    }
    const changes = new MutationObserver(schedule);
    changes.observe(root, { attributes: true, attributeFilter: ['data-ui-shell', 'class', 'lang'] });
    changes.observe(view, { attributes: true, attributeFilter: ['class'] });
    changes.observe(scene, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class', 'hidden'] });
    const onFontsUpdated = () => {
        fontRevision += 1;
        schedule();
    };
    document.fonts?.ready.then(onFontsUpdated);
    document.fonts?.addEventListener('loadingdone', onFontsUpdated);
    schedule();
})();
