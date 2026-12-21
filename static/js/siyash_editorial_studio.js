// ============================================================================
// SIYASH HAUTE PARFUMERIE — EDITORIAL DESIGN SYSTEM (SHARED 1080p CANVAS CORE)
// ============================================================================
(function (global) {
  'use strict';

  const PALETTES = {
    noir: {
      name: 'Siyash Noir (Monocromo Signature)',
      isLight: false,
      bgCenter: '#161618',
      bgEdge: '#070708',
      splitAltBg: '#0E0E10',
      splitLightPanel: '#F7F6F3',
      title: '#FFFFFF',
      subtitle: '#DCDCE0',
      kicker: '#B2B2B8',
      accent: '#FFFFFF',
      price: '#FFFFFF',
      strike: 'rgba(255, 255, 255, 0.45)',
      body: '#C8C8CE',
      muted: '#82828A',
      hairline: 'rgba(255, 255, 255, 0.18)',
      hairlineSoft: 'rgba(255, 255, 255, 0.08)',
      accentRule: 'rgba(255, 255, 255, 0.36)',
      watermark: 'rgba(255, 255, 255, 0.035)',
      couponBg: 'rgba(255, 255, 255, 0.05)',
      couponBorder: 'rgba(255, 255, 255, 0.24)',
      cardBorder: 'rgba(255, 255, 255, 0.16)',
      glow: 'rgba(255, 255, 255, 0.09)'
    },
    ivory: {
      name: 'Atelier Blanc (Porcelana & Tinta)',
      isLight: true,
      bgCenter: '#FFFFFF',
      bgEdge: '#F2F0EB',
      splitAltBg: '#EAE7E0',
      splitLightPanel: '#FFFFFF',
      title: '#0A0A0B',
      subtitle: '#353538',
      kicker: '#57575C',
      accent: '#0A0A0B',
      price: '#000000',
      strike: 'rgba(10, 10, 11, 0.42)',
      body: '#2C2C30',
      muted: '#6E6E74',
      hairline: 'rgba(10, 10, 11, 0.16)',
      hairlineSoft: 'rgba(10, 10, 11, 0.07)',
      accentRule: 'rgba(10, 10, 11, 0.34)',
      watermark: 'rgba(10, 10, 11, 0.032)',
      couponBg: 'rgba(10, 10, 11, 0.035)',
      couponBorder: 'rgba(10, 10, 11, 0.22)',
      cardBorder: 'rgba(10, 10, 11, 0.12)',
      glow: 'rgba(10, 10, 11, 0.05)'
    },
    marfil: {
      name: 'Papel Marfil (Editorial Cremoso)',
      isLight: true,
      bgCenter: '#FAF7F1',
      bgEdge: '#ECE5D8',
      splitAltBg: '#E3DACB',
      splitLightPanel: '#FAF7F1',
      title: '#161310',
      subtitle: '#423B33',
      kicker: '#665C50',
      accent: '#1C1712',
      price: '#14110E',
      strike: 'rgba(22, 19, 16, 0.44)',
      body: '#352F29',
      muted: '#786E62',
      hairline: 'rgba(22, 19, 16, 0.16)',
      hairlineSoft: 'rgba(22, 19, 16, 0.07)',
      accentRule: 'rgba(116, 98, 72, 0.42)',
      watermark: 'rgba(22, 19, 16, 0.035)',
      couponBg: 'rgba(22, 19, 16, 0.04)',
      couponBorder: 'rgba(116, 98, 72, 0.34)',
      cardBorder: 'rgba(22, 19, 16, 0.12)',
      glow: 'rgba(116, 98, 72, 0.08)'
    },
    stone: {
      name: 'Gris Galería (Piedra Francesa)',
      isLight: true,
      bgCenter: '#ECEAE5',
      bgEdge: '#DCD9D1',
      splitAltBg: '#D1CDC4',
      splitLightPanel: '#F3F1ED',
      title: '#111112',
      subtitle: '#3A3936',
      kicker: '#585652',
      accent: '#111112',
      price: '#0B0B0C',
      strike: 'rgba(17, 17, 18, 0.44)',
      body: '#302F2D',
      muted: '#696762',
      hairline: 'rgba(17, 17, 18, 0.17)',
      hairlineSoft: 'rgba(17, 17, 18, 0.08)',
      accentRule: 'rgba(17, 17, 18, 0.34)',
      watermark: 'rgba(17, 17, 18, 0.035)',
      couponBg: 'rgba(17, 17, 18, 0.04)',
      couponBorder: 'rgba(17, 17, 18, 0.24)',
      cardBorder: 'rgba(17, 17, 18, 0.13)',
      glow: 'rgba(17, 17, 18, 0.06)'
    },
    champagne: {
      name: 'Obsidian & Champagne (Lujo Nocturno)',
      isLight: false,
      bgCenter: '#1A1713',
      bgEdge: '#080706',
      splitAltBg: '#12100D',
      splitLightPanel: '#FAF7F1',
      title: '#FAF8F4',
      subtitle: '#DCD0BC',
      kicker: '#CEBE9F',
      accent: '#DFCFAF',
      price: '#EFE3CB',
      strike: 'rgba(239, 227, 203, 0.44)',
      body: '#C8C1B6',
      muted: '#90887C',
      hairline: 'rgba(214, 196, 164, 0.22)',
      hairlineSoft: 'rgba(214, 196, 164, 0.10)',
      accentRule: 'rgba(214, 196, 164, 0.42)',
      watermark: 'rgba(214, 196, 164, 0.04)',
      couponBg: 'rgba(214, 196, 164, 0.07)',
      couponBorder: 'rgba(214, 196, 164, 0.34)',
      cardBorder: 'rgba(214, 196, 164, 0.26)',
      glow: 'rgba(214, 196, 164, 0.14)'
    },
    burgundy: {
      name: 'Terciopelo Burdeos (Haute Couture)',
      isLight: false,
      bgCenter: '#200C12',
      bgEdge: '#090305',
      splitAltBg: '#16070C',
      splitLightPanel: '#FBF7F6',
      title: '#FAF5F3',
      subtitle: '#E2CBC4',
      kicker: '#D8BEB5',
      accent: '#E8D2C8',
      price: '#F5E7E0',
      strike: 'rgba(245, 231, 224, 0.42)',
      body: '#CEBAB4',
      muted: '#9A8288',
      hairline: 'rgba(232, 210, 200, 0.22)',
      hairlineSoft: 'rgba(232, 210, 200, 0.09)',
      accentRule: 'rgba(232, 210, 200, 0.42)',
      watermark: 'rgba(232, 210, 200, 0.04)',
      couponBg: 'rgba(232, 210, 200, 0.07)',
      couponBorder: 'rgba(232, 210, 200, 0.32)',
      cardBorder: 'rgba(232, 210, 200, 0.24)',
      glow: 'rgba(175, 45, 78, 0.20)'
    },
    emerald: {
      name: 'Esmeralda Botánica (Maison Niche)',
      isLight: false,
      bgCenter: '#0D1B16',
      bgEdge: '#040A08',
      splitAltBg: '#08130F',
      splitLightPanel: '#F5F6F3',
      title: '#F6F5F0',
      subtitle: '#CEDAD2',
      kicker: '#B7C8BD',
      accent: '#DCE6DE',
      price: '#F1EFE7',
      strike: 'rgba(241, 239, 231, 0.42)',
      body: '#BAC8BF',
      muted: '#7E9185',
      hairline: 'rgba(206, 218, 210, 0.20)',
      hairlineSoft: 'rgba(206, 218, 210, 0.09)',
      accentRule: 'rgba(206, 218, 210, 0.38)',
      watermark: 'rgba(206, 218, 210, 0.04)',
      couponBg: 'rgba(206, 218, 210, 0.06)',
      couponBorder: 'rgba(206, 218, 210, 0.30)',
      cardBorder: 'rgba(206, 218, 210, 0.22)',
      glow: 'rgba(42, 128, 96, 0.18)'
    },
    midnight: {
      name: 'Medianoche Índigo (Zafiro Editorial)',
      isLight: false,
      bgCenter: '#0D1422',
      bgEdge: '#04070E',
      splitAltBg: '#080E18',
      splitLightPanel: '#F6F8FB',
      title: '#F8FAFC',
      subtitle: '#CBD5E1',
      kicker: '#B5C4D8',
      accent: '#E2E8F0',
      price: '#F8FAFC',
      strike: 'rgba(248, 250, 252, 0.42)',
      body: '#B8C5D6',
      muted: '#7B8BA1',
      hairline: 'rgba(203, 213, 225, 0.20)',
      hairlineSoft: 'rgba(203, 213, 225, 0.09)',
      accentRule: 'rgba(203, 213, 225, 0.38)',
      watermark: 'rgba(203, 213, 225, 0.04)',
      couponBg: 'rgba(203, 213, 225, 0.06)',
      couponBorder: 'rgba(203, 213, 225, 0.30)',
      cardBorder: 'rgba(203, 213, 225, 0.22)',
      glow: 'rgba(56, 102, 189, 0.20)'
    }
  };

  const TYPOGRAPHIES = {
    signature: {
      name: 'Siyash Signature (Cormorant + Jost)',
      display: '"Cormorant Garamond", Georgia, serif',
      sans: '"Jost", "Inter", sans-serif',
      displayWeight: '400',
      priceWeight: '500'
    },
    didone: {
      name: 'Alta Moda Didone (Bodoni Moda + Jost)',
      display: '"Bodoni Moda", "Cormorant Garamond", Georgia, serif',
      sans: '"Jost", "Inter", sans-serif',
      displayWeight: '400',
      priceWeight: '500'
    },
    paris: {
      name: 'Maison Parisina (Playfair + Montserrat)',
      display: '"Playfair Display", "Cormorant Garamond", Georgia, serif',
      sans: '"Montserrat", "Jost", sans-serif',
      displayWeight: '400',
      priceWeight: '500'
    },
    imperial: {
      name: 'Grabado Imperial (Cinzel + Jost)',
      display: '"Cinzel", "Cormorant Garamond", Georgia, serif',
      sans: '"Jost", "Inter", sans-serif',
      displayWeight: '500',
      priceWeight: '500'
    }
  };

  function getPalette(key) {
    return PALETTES[key] || PALETTES.noir;
  }

  function getTypography(key) {
    return TYPOGRAPHIES[key] || TYPOGRAPHIES.signature;
  }

  function formatCLP(val) {
    const n = Math.round(Number(val) || 0);
    return '$' + n.toLocaleString('es-CL');
  }

  function computeCouponDiscount(price, coupon) {
    const base = Math.max(0, Math.round(Number(price) || 0));
    if (!coupon || !coupon.codigo) {
      return { finalPrice: base, discountAmt: 0, label: '', belowMin: false };
    }
    const tipo = (coupon.tipo || 'porcentaje').toLowerCase();
    const valor = Math.max(0, Math.round(Number(coupon.valor) || 0));
    const minCompra = Math.max(0, Math.round(Number(coupon.minimo_compra) || 0));
    const label = tipo === 'porcentaje' ? `${valor}% OFF` : `${formatCLP(valor)} OFF`;
    let disc = 0;
    if (base > 0 && valor > 0) {
      disc = tipo === 'porcentaje' ? Math.round(base * (valor / 100)) : Math.min(base, valor);
    }
    disc = Math.max(0, Math.min(base, disc));
    return {
      finalPrice: Math.max(0, base - disc),
      discountAmt: disc,
      label: label,
      belowMin: minCompra > 0 && base > 0 && base < minCompra,
      minCompra: minCompra
    };
  }

  function measureTrackedWidth(context, text, tracking) {
    if (!text) return 0;
    const chars = Array.from(String(text));
    let total = 0;
    for (let i = 0; i < chars.length; i++) {
      total += context.measureText(chars[i]).width;
      if (i < chars.length - 1) total += tracking;
    }
    return total;
  }

  function drawTrackedTextAligned(context, text, anchorX, y, tracking, align) {
    if (!text) return 0;
    const chars = Array.from(String(text));
    const totalWidth = measureTrackedWidth(context, text, tracking);
    let x = anchorX;
    if (align === 'center' || !align) x = anchorX - totalWidth / 2;
    else if (align === 'right') x = anchorX - totalWidth;

    const prevAlign = context.textAlign;
    context.textAlign = 'left';
    for (let i = 0; i < chars.length; i++) {
      context.fillText(chars[i], x, y);
      x += context.measureText(chars[i]).width + tracking;
    }
    context.textAlign = prevAlign;
    return totalWidth;
  }

  function drawTrackedText(context, text, centerX, y, tracking) {
    return drawTrackedTextAligned(context, text, centerX, y, tracking, 'center');
  }

  function wrapParagraphs(context, text, maxWidth) {
    if (!text || !String(text).trim()) return [];
    const paragraphs = String(text).split(/\r?\n/);
    const allLines = [];

    for (let pIdx = 0; pIdx < paragraphs.length; pIdx++) {
      const trimmed = paragraphs[pIdx].trim();
      if (!trimmed) {
        if (allLines.length > 0 && allLines[allLines.length - 1] !== '') {
          allLines.push('');
        }
        continue;
      }
      const rawWords = trimmed.split(/\s+/);
      const words = [];
      for (let w = 0; w < rawWords.length; w++) {
        const token = rawWords[w];
        if (context.measureText(token).width <= maxWidth) {
          words.push(token);
        } else {
          let chunk = '';
          for (const ch of Array.from(token)) {
            if (chunk && context.measureText(chunk + ch).width > maxWidth) {
              words.push(chunk);
              chunk = ch;
            } else {
              chunk += ch;
            }
          }
          if (chunk) words.push(chunk);
        }
      }

      let currentLine = words[0] || '';
      for (let i = 1; i < words.length; i++) {
        const candidate = currentLine + ' ' + words[i];
        if (context.measureText(candidate).width <= maxWidth) {
          currentLine = candidate;
        } else {
          allLines.push(currentLine);
          currentLine = words[i];
        }
      }
      if (currentLine) allLines.push(currentLine);
    }
    while (allLines.length > 0 && allLines[allLines.length - 1] === '') {
      allLines.pop();
    }
    return allLines;
  }

  function truncateLines(lines, limit) {
    if (lines.length <= limit) return lines;
    const sliced = lines.slice(0, limit);
    while (sliced.length > 1 && sliced[sliced.length - 1] === '') {
      sliced.pop();
    }
    const lastIdx = sliced.length - 1;
    if (lastIdx >= 0 && sliced[lastIdx] !== '') {
      sliced[lastIdx] = sliced[lastIdx].replace(/[.,;:\s]+$/, '') + '…';
    }
    return sliced;
  }

  function drawRoundedRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    if (ctx.roundRect) {
      ctx.roundRect(x, y, w, h, r);
    } else {
      ctx.moveTo(x + r, y);
      ctx.lineTo(x + w - r, y);
      ctx.quadraticCurveTo(x + w, y, x + w, y + r);
      ctx.lineTo(x + w, y + h - r);
      ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
      ctx.lineTo(x + r, y + h);
      ctx.quadraticCurveTo(x, y + h, x, y + h - r);
      ctx.lineTo(x, y + r);
      ctx.quadraticCurveTo(x, y, x + r, y);
    }
    ctx.closePath();
  }

  function drawArchPath(ctx, x, y, w, h) {
    const r = w / 2;
    ctx.beginPath();
    ctx.moveTo(x, y + h);
    ctx.lineTo(x, y + r);
    ctx.arc(x + r, y + r, r, Math.PI, 0, false);
    ctx.lineTo(x + w, y + h);
    ctx.closePath();
  }

  function drawBackdrop(ctx, width, height, p, isPost) {
    const bgGrad = ctx.createRadialGradient(
      width * 0.5,
      isPost ? height * 0.40 : height * 0.36,
      90,
      width * 0.5,
      height * 0.5,
      isPost ? width * 0.85 : height * 0.75
    );
    bgGrad.addColorStop(0, p.bgCenter);
    bgGrad.addColorStop(1, p.bgEdge);
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, width, height);
  }

  function drawEditorialFrame(ctx, width, height, p, frameStyle, pad) {
    if (frameStyle === 'open' || frameStyle === 'none') return;

    ctx.save();
    ctx.strokeStyle = p.hairline;
    ctx.lineWidth = 1;
    ctx.strokeRect(pad + 0.5, pad + 0.5, width - (pad * 2) - 1, height - (pad * 2) - 1);

    if (frameStyle === 'double') {
      const innerPad = pad + (height > 1200 ? 18 : 13);
      ctx.strokeStyle = p.hairlineSoft;
      ctx.strokeRect(innerPad + 0.5, innerPad + 0.5, width - (innerPad * 2) - 1, height - (innerPad * 2) - 1);
    } else if (frameStyle === 'museum') {
      // Minimalist gallery corner registration ticks (architectural, NOT gold brackets)
      const tick = height > 1200 ? 22 : 16;
      const ins = pad - 10;
      ctx.strokeStyle = p.accentRule;
      ctx.lineWidth = 1;
      ctx.beginPath();
      // Top-left
      ctx.moveTo(ins, ins + tick); ctx.lineTo(ins, ins); ctx.lineTo(ins + tick, ins);
      // Top-right
      ctx.moveTo(width - ins - tick, ins); ctx.lineTo(width - ins, ins); ctx.lineTo(width - ins, ins + tick);
      // Bottom-left
      ctx.moveTo(ins, height - ins - tick); ctx.lineTo(ins, height - ins); ctx.lineTo(ins + tick, height - ins);
      // Bottom-right
      ctx.moveTo(width - ins - tick, height - ins); ctx.lineTo(width - ins, height - ins); ctx.lineTo(width - ins, height - ins - tick);
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawWatermarkMonogram(ctx, width, height, p, typo, label, yPos) {
    ctx.save();
    ctx.fillStyle = p.watermark;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    const text = (label || 'SIYASH').toUpperCase();
    let fontSize = text.length <= 2 ? (height > 1200 ? 640 : 480) : (height > 1200 ? 240 : 195);
    ctx.font = `400 ${fontSize}px ${typo.display}`;
    while (fontSize > 90 && ctx.measureText(text).width > width * 0.92) {
      fontSize -= 14;
      ctx.font = `400 ${fontSize}px ${typo.display}`;
    }
    ctx.fillText(text, width / 2, yPos || (height * 0.48));
    ctx.restore();
  }

  function drawStrikethroughText(ctx, text, x, y, align, color, lineColor, font) {
    ctx.save();
    ctx.font = font;
    ctx.fillStyle = color;
    ctx.textAlign = align || 'center';
    ctx.fillText(text, x, y);
    const w = ctx.measureText(text).width;
    let startX = x - w / 2;
    if (align === 'left') startX = x;
    else if (align === 'right') startX = x - w;
    // Slight editorial diagonal/mid strike
    const m = ctx.measureText('0');
    const midOffset = (m.actualBoundingBoxAscent ? m.actualBoundingBoxAscent * 0.38 : 8);
    ctx.strokeStyle = lineColor || color;
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(startX - 4, y - midOffset + 1);
    ctx.lineTo(startX + w + 4, y - midOffset - 1);
    ctx.stroke();
    ctx.restore();
    return w;
  }

  /**
   * Renders an editorial commercial pricing + coupon signature block.
   * Works cleanly for all 4 combinations:
   *  - standard single price
   *  - price comparison only (oldPrice vs currentPrice)
   *  - coupon only (with or without a price)
   *  - BOTH price comparison + coupon stacked cleanly with total savings
   *
   * Returns total vertical height consumed so caller layouts never collide.
   */
  function drawCommercialBlock(ctx, opts) {
    const {
      x,
      y,
      maxWidth,
      align = 'center',
      palette: p,
      typo,
      scale = 1,
      currentPrice = 0,
      compareActive = false,
      oldPrice = 0,
      coupon = null,
      priceStyle = 'sculpted'
    } = opts;

    const hasCurrent = currentPrice > 0;
    const hasCompare = Boolean(compareActive && hasCurrent && oldPrice > currentPrice);
    const hasCoupon = Boolean(coupon && coupon.codigo);

    const couponCalc = hasCoupon ? computeCouponDiscount(currentPrice, coupon) : null;
    const heroPrice = (hasCoupon && hasCurrent && couponCalc.discountAmt > 0)
      ? couponCalc.finalPrice
      : currentPrice;

    const effectiveOld = hasCompare
      ? oldPrice
      : (hasCoupon && hasCurrent && couponCalc.discountAmt > 0 ? currentPrice : 0);

    const totalSavings = (effectiveOld > heroPrice && heroPrice > 0) ? (effectiveOld - heroPrice) : 0;
    const totalPct = (effectiveOld > 0 && totalSavings > 0) ? Math.round((totalSavings / effectiveOld) * 100) : 0;

    let curY = y;

    // 1) Top comparison line (if comparing price or showing original price before coupon)
    if (hasCompare && hasCoupon && hasCurrent && couponCalc.discountAmt > 0) {
      // 3-tier transparent breakdown: NORMAL $old (strikethrough) · OFERTA $current
      const oldLabel = formatCLP(oldPrice);
      const offerLabel = `OFERTA ${formatCLP(currentPrice)}`;
      const fSize = Math.round(24 * scale);
      const oldFont = `500 ${fSize}px ${typo.sans}`;
      const offerFont = `600 ${Math.round(18 * scale)}px ${typo.sans}`;

      ctx.save();
      ctx.font = oldFont;
      const oldW = ctx.measureText(oldLabel).width;
      ctx.font = offerFont;
      const sepText = '  ·  ';
      const sepW = ctx.measureText(sepText).width;
      const offerW = measureTrackedWidth(ctx, offerLabel, 2.4 * scale);
      const totalW = oldW + sepW + offerW;

      let startX = x - totalW / 2;
      if (align === 'left') startX = x;
      else if (align === 'right') startX = x - totalW;

      drawStrikethroughText(ctx, oldLabel, startX, curY, 'left', p.strike, p.strike, oldFont);
      ctx.font = offerFont;
      ctx.fillStyle = p.muted;
      ctx.textAlign = 'left';
      ctx.fillText(sepText, startX + oldW, curY - 1);
      ctx.fillStyle = p.subtitle;
      drawTrackedTextAligned(ctx, offerLabel, startX + oldW + sepW, curY - 1, 2.4 * scale, 'left');
      ctx.restore();

      curY += Math.round(62 * scale);
    } else if (hasCompare || (hasCoupon && hasCurrent && couponCalc.discountAmt > 0)) {
      const refPrice = hasCompare ? oldPrice : currentPrice;
      const prefix = hasCompare ? 'ANTES ' : 'NORMAL ';
      const refStr = formatCLP(refPrice);
      const fLabel = Math.round(17 * scale);
      const fNum = Math.round(27 * scale);
      const labelFont = `600 ${fLabel}px ${typo.sans}`;
      const numFont = `500 ${fNum}px ${typo.sans}`;

      ctx.save();
      ctx.font = labelFont;
      const preW = measureTrackedWidth(ctx, prefix, 3.0 * scale);
      ctx.font = numFont;
      const numW = ctx.measureText(refStr).width;
      const gap = Math.round(10 * scale);
      const totalW = preW + gap + numW;

      let startX = x - totalW / 2;
      if (align === 'left') startX = x;
      else if (align === 'right') startX = x - totalW;

      ctx.font = labelFont;
      ctx.fillStyle = p.kicker;
      drawTrackedTextAligned(ctx, prefix, startX, curY - 2, 3.0 * scale, 'left');
      drawStrikethroughText(ctx, refStr, startX + preW + gap, curY, 'left', p.strike, p.strike, numFont);
      ctx.restore();

      curY += Math.round(66 * scale);
    }

    // 2) Hero Sculpted Price (when a price is present)
    if (hasCurrent) {
      const priceText = formatCLP(heroPrice);
      let priceFontSize = Math.round(80 * scale);
      let priceFont = `${typo.priceWeight} ${priceFontSize}px ${typo.display}`;
      let tracking = 1.8 * scale;

      if (priceStyle === 'haute') {
        priceFontSize = Math.round(70 * scale);
        priceFont = `${typo.priceWeight} ${priceFontSize}px ${typo.display}`;
        tracking = 2.2 * scale;
      } else if (priceStyle === 'minimal') {
        priceFontSize = Math.round(62 * scale);
        priceFont = `600 ${priceFontSize}px ${typo.sans}`;
        tracking = 3.2 * scale;
      }

      ctx.save();
      ctx.font = priceFont;
      while (priceFontSize > 34 && measureTrackedWidth(ctx, priceText, tracking) > maxWidth) {
        priceFontSize -= 3;
        priceFont = priceStyle === 'minimal'
          ? `600 ${priceFontSize}px ${typo.sans}`
          : `${typo.priceWeight} ${priceFontSize}px ${typo.display}`;
        ctx.font = priceFont;
      }
      ctx.fillStyle = p.price;
      const drawnW = drawTrackedTextAligned(ctx, priceText, x, curY, tracking, align);

      if (priceStyle === 'haute' && align === 'center') {
        const ruleY = curY - Math.round(priceFontSize * 0.30);
        const gap = Math.round(18 * scale);
        const len = Math.round(42 * scale);
        ctx.strokeStyle = p.accentRule;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(x - drawnW / 2 - gap - len, ruleY);
        ctx.lineTo(x - drawnW / 2 - gap, ruleY);
        ctx.moveTo(x + drawnW / 2 + gap, ruleY);
        ctx.lineTo(x + drawnW / 2 + gap + len, ruleY);
        ctx.stroke();
      }
      ctx.restore();

      curY += Math.round(34 * scale);

      // Savings micro-line (crisp, high-legibility editorial typography)
      if (totalSavings > 0) {
        const saveLabel = `AHORRAS ${formatCLP(totalSavings)}  ·  -${totalPct}%`;
        ctx.save();
        ctx.font = `600 ${Math.round(17 * scale)}px ${typo.sans}`;
        ctx.fillStyle = p.subtitle;
        drawTrackedTextAligned(ctx, saveLabel, x, curY + Math.round(4 * scale), 3.4 * scale, align);
        ctx.restore();
        curY += Math.round(36 * scale);
      }
    }

    // 3) Architectural Coupon Signature Bar (whenever a coupon is selected)
    if (hasCoupon) {
      const boxH = Math.round((hasCurrent ? 58 : 88) * scale);
      const codeStr = String(coupon.codigo || '').toUpperCase();
      const benefitStr = couponCalc.label;
      const lineText = hasCurrent
        ? `CON CÓDIGO   ${codeStr}   ·   ${benefitStr}`
        : `CÓDIGO   ${codeStr}   ·   ${benefitStr}`;

      ctx.save();
      let cFontSize = Math.round((hasCurrent ? 17.5 : 21) * scale);
      let track = (hasCurrent ? 3.4 : 4.2) * scale;
      const padX = Math.round(28 * scale);
      ctx.font = `600 ${cFontSize}px ${typo.sans}`;
      let textW = measureTrackedWidth(ctx, lineText, track);
      while ((textW + padX * 2) > maxWidth && cFontSize > 11) {
        cFontSize -= 0.8;
        track = Math.max(1.2, track * 0.86);
        ctx.font = `600 ${cFontSize}px ${typo.sans}`;
        textW = measureTrackedWidth(ctx, lineText, track);
      }
      const boxW = Math.min(maxWidth, Math.max(Math.round(310 * scale), textW + padX * 2));

      let boxX = x - boxW / 2;
      if (align === 'left') boxX = x;
      else if (align === 'right') boxX = x - boxW;
      const boxY = curY + Math.round(6 * scale);

      ctx.fillStyle = p.couponBg;
      ctx.fillRect(boxX, boxY, boxW, boxH);

      // Architectural top & bottom hairlines (Haute Parfumerie aesthetic — no rounded pill stickers)
      ctx.strokeStyle = p.couponBorder;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(boxX, boxY + 0.5);
      ctx.lineTo(boxX + boxW, boxY + 0.5);
      ctx.moveTo(boxX, boxY + boxH - 0.5);
      ctx.lineTo(boxX + boxW, boxY + boxH - 0.5);
      ctx.stroke();

      // Subtle side corner ticks
      const tick = Math.round(9 * scale);
      ctx.strokeStyle = p.accentRule;
      ctx.beginPath();
      ctx.moveTo(boxX + 0.5, boxY); ctx.lineTo(boxX + 0.5, boxY + tick);
      ctx.moveTo(boxX + boxW - 0.5, boxY); ctx.lineTo(boxX + boxW - 0.5, boxY + tick);
      ctx.moveTo(boxX + 0.5, boxY + boxH); ctx.lineTo(boxX + 0.5, boxY + boxH - tick);
      ctx.moveTo(boxX + boxW - 0.5, boxY + boxH); ctx.lineTo(boxX + boxW - 0.5, boxY + boxH - tick);
      ctx.stroke();

      const textAnchorX = boxX + boxW / 2;
      ctx.fillStyle = p.accent;
      const textY = hasCurrent
        ? (boxY + boxH / 2 + Math.round(6 * scale))
        : (boxY + Math.round(boxH * 0.44));
      drawTrackedTextAligned(ctx, lineText, textAnchorX, textY, track, 'center');

      if (!hasCurrent) {
        const subInfo = couponCalc.minCompra > 0
          ? `VÁLIDO EN COMPRAS SOBRE ${formatCLP(couponCalc.minCompra)} · SIYASH.CL`
          : 'APLICABLE EN EL CARRITO · SIYASH.CL';
        ctx.font = `500 ${Math.round(13.5 * scale)}px ${typo.sans}`;
        ctx.fillStyle = p.kicker;
        drawTrackedTextAligned(ctx, subInfo, textAnchorX, boxY + Math.round(boxH * 0.78), 2.5 * scale, 'center');
      }

      ctx.restore();
      curY = boxY + boxH + Math.round(16 * scale);
    }

    return curY - y;
  }

  global.SiyashEditorial = {
    PALETTES,
    TYPOGRAPHIES,
    getPalette,
    getTypography,
    formatCLP,
    computeCouponDiscount,
    measureTrackedWidth,
    drawTrackedText,
    drawTrackedTextAligned,
    wrapParagraphs,
    truncateLines,
    drawRoundedRect,
    drawArchPath,
    drawBackdrop,
    drawEditorialFrame,
    drawWatermarkMonogram,
    drawStrikethroughText,
    drawCommercialBlock
  };
})(window);
