from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STORY_JS = (ROOT / 'static/js/story.js').read_text(encoding='utf-8')
STORY_CSS = (ROOT / 'static/css/story.css').read_text(encoding='utf-8')
STORY_HTML = (ROOT / 'templates/story.html').read_text(encoding='utf-8')


def test_story_book_slot_ui_uses_the_relic_scaled_limit():
    assert 'function storyEnchantmentBookLimit(playerLike)' in STORY_JS
    assert "String(relicId || '') === 'book_slots'" in STORY_JS
    assert 'renderStoryBookSlots' in STORY_JS
    assert 'story-hud-books-label' in STORY_JS


def test_foresight_reward_cards_auto_fit_instead_of_breaking_the_third_column():
    assert '#story-reward-options.story-card-choice-grid' in STORY_CSS
    assert 'repeat(auto-fit, minmax(150px, 1fr))' in STORY_CSS


def test_story_book_inventory_and_codex_share_the_rich_text_renderer():
    tile = STORY_JS.split('function createStoryEnchantmentBookTile(', 1)[1].split(
        'function storyEnchantmentBookLimit(', 1,
    )[0]
    inventory = STORY_JS.split('function renderStoryEnchantmentBooks(', 1)[1].split(
        'function requestStoryEnchantmentBookDiscard(', 1,
    )[0]
    codex = STORY_JS.split('function renderStoryCodexEnchantmentBooks(', 1)[1].split(
        'function storyCodexTermDefinition(', 1,
    )[0]

    assert 'appendStoryRichText(description, localize(definition.description));' in tile
    assert 'createStoryEnchantmentBookTile(book)' in inventory
    assert 'createStoryEnchantmentBookTile({ book_id: record.id }, { actions: false })' in codex


def test_story_book_references_reuse_card_term_row_style():
    references = STORY_JS[STORY_JS.index('function appendStoryInlineReferences('):]
    assert "list.className = 'story-card-terms-list';" in references
    assert 'appendStoryTermRow(list, {' in references


def test_story_rest_train_option_is_rendered_when_room_offers_it():
    assert "if ((room.options || []).includes('train'))" in STORY_JS
    assert "storyAction('resolve_room', { option: 'train' })" in STORY_JS
    assert "restTrain: '锻炼'" in STORY_JS


def test_story_settings_offer_hand_order_and_story_hand_renders_badges():
    assert 'id="story-settings-hand-order"' in STORY_HTML
    assert "handOrder: '显示手牌序数'" in STORY_JS
    assert 'storyShowHandOrder' in STORY_JS
    assert 'story-hand-order-badge' in STORY_JS
    assert '.story-hand-order-badge' in STORY_CSS
