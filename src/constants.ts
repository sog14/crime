export const DISTRICTS = ['Sitamarhi', 'Sheohar'] as const;

export const ALL_BIHAR_DISTRICTS = [
  'Arariya', 'Arwal', 'ATS', 'Aurangabad', 'Bagaha', 'Banka', 'Begusarai',
  'Bhabhua', 'Bhagalpur', 'Bhojpur', 'Buxar', 'CID (Patna)', 'Darbhanga',
  'East Champaran', 'Economic Offence Unit (EOU)', 'Gaya', 'Gopalganj',
  'Jamui', 'Jehanabad', 'Katihar', 'Khagaria', 'Kishanganj', 'Lakhisarai',
  'Madhepura', 'Madhubani', 'Munger', 'Muzaffarpur', 'Nalanda', 'Naugachhia',
  'Nawada', 'Other', 'Patna', 'Purnia', 'Rail Jamalpur', 'Rail Katihar',
  'Rail Muzaffarpur', 'Rail Patna', 'Rohtas', 'Saharsa', 'Samastipur',
  'Saran', 'Sheikhpura', 'Sheohar', 'Sitamarhi', 'Siwan',
  'Spl.Vigilance Unit (SVU)', 'Supaul', 'Vaishali',
  'Vigilance Investigation Bureau (VIB)', 'West Champaran'
] as const;

export const POLICE_STATIONS: Record<string, string[]> = {
  'Sitamarhi': [
    'Sitamarhi Nagar PS', 'Dumra PS', 'Riga PS', 'Bairgania PS', 'Majorganj PS', 
    'Suppi PS', 'Sonvarsha PS', 'Parihar Ps', 'Bela PS', 'Bathnaha PS', 
    'Sahiyara PS', 'Punaura PS', 'Mehsaul PS', 'Mahila PS', 'SC/ST PS', 
    'Sitamarhi cyber PS', 'Pupri PS', 'Sursand PS', 'Bajpatti PS', 'Naanpur PS', 
    'Chauraut PS', 'bhitha', 'Bokhra PS', 'Belsand PS', 'Parsauni PS', 
    'Runi Saidpur PS', 'Mahindbara PS', 'Traffic PS', 'Bhutahi PS', 'Garaha PS', 
    'Kanhauli PS'
  ],
  'Sheohar': [
    'Fatapur PS', 'Hiramma PS', 'Mahila PS', 'Piprahi PS', 'Puruahiya PS', 
    'SC/ST PS', 'Shayam Bhathan PS', 'Sheohar cyber PS', 'Sheohar PS', 
    'Tariyani Chapra PS', 'Tariyani PS', 'Traffic PS'
  ]
};
