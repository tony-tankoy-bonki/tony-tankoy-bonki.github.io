// Copy a project below to add another. The filters follow the categories.
// Each picture can be a local SVG, JPEG, WebP or PNG. Links are optional.
const projects = [
  {
    name: 'Hush',
    category: 'Apps',
    platform: 'iPhone',
    summary: 'Instagram messages and friends’ posts without the Reels feed.',
    picture: 'assets/inbox.png',
    appIcon: 'assets/hush.png',
    description: 'Hush opens Instagram’s mobile site and hides the Reels feed, Explore and suggested posts. Your chats and Stories stay within reach.',
    detail: 'Reply to a sample message in the browser demo. No sign-in or download needed.',
    links: [
      {label: 'Try the demo', url: 'https://tony-tankoy-bonki.github.io/Hush/demo/'},
      {label: 'App Store', url: 'https://apps.apple.com/app/id6849283144'}
    ]
  },
  {
    name: 'Screenroom',
    category: 'Apps',
    platform: 'Windows · iPhone prototype',
    summary: 'A personal media player that remembers where you left off.',
    picture: 'assets/screenroom.svg',
    description: 'Screenroom brings a media library, watch progress and playback controls together. You can organise films into collections, switch profiles and pick up a show where you stopped.',
    detail: 'I started on Windows and am exploring how the same controls can work on a smaller iPhone screen.'
  },
  {
    name: 'HandTrace Studio',
    category: 'Tools',
    platform: 'Windows · iPhone camera',
    summary: 'Track hand movements on a PC using an iPhone camera.',
    picture: 'assets/handtrace.svg',
    description: 'HandTrace Studio uses an iPhone connected by USB as a camera for a Windows PC. It tracks up to 21 points on one hand, with the processing done locally on the PC.',
    detail: 'Switch between a skeleton overlay and fingertip markers to check the shape of a grip, or replay a recording to inspect a movement again.'
  }
];

if (typeof module !== 'undefined') module.exports = projects;
